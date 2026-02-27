import socket
import threading
import json
import time
import struct

MCAST_GRP = '239.255.0.1'
MCAST_PORT = 50000
MCAST_TTL = 1
HOST = '0.0.0.0'
PORT = 9090
BUFFER_SIZE = 4096

clients = {}
groups = {}
clients_lock = threading.Lock()
groups_lock = threading.Lock()

def broadcast_full_list():


    user_list_payload = {}
    all_groups_copy = {}
    all_clients_copy = {}

    with clients_lock:
        all_clients_copy = clients.copy()
        for username, data in all_clients_copy.items():
            user_list_payload[username] = {
                "ip": data[1],
                "p2p_port": data[2],
                "file_port": data[3],
                "alias": data[4],
                "avatar": data[5]
            }

    with groups_lock:
        all_groups_copy = groups.copy()

    for username_to_send, client_data in all_clients_copy.items():

        groups_payload_for_client = {}
        for group_name, group_data in all_groups_copy.items():
            if username_to_send in group_data.get('members', []):
                groups_payload_for_client[group_name] = group_data

        payload = json.dumps({
            "type": "full_list_update",
            "users": user_list_payload,
            "groups": groups_payload_for_client
        })

        try:
            connection = client_data[0]
            connection.sendall((payload + "END_JSON").encode('utf-8'))
        except Exception as e:
            print(f"[Server] Error enviando lista personalizada a {username_to_send}: {e}")


def multicast_send_user_list():

    try:
        user_list_payload = {}
        all_clients_copy = {}
        with clients_lock:
            all_clients_copy = clients.copy()
            for username, data in all_clients_copy.items():
                user_list_payload[username] = {
                    "ip": data[1],
                    "p2p_port": data[2],
                    "file_port": data[3],
                    "alias": data[4],
                    "avatar": data[5] if len(data) > 5 else None
                }
        message = {"type": "user_list", "users": user_list_payload, "ts": time.time()}
        data = json.dumps(message).encode("utf-8")

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)

        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, struct.pack('b', MCAST_TTL))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, struct.pack('b', 1))
        except OSError:
            pass
        sock.sendto(data, (MCAST_GRP, MCAST_PORT))
        sock.close()
    except Exception as e:
        print(f"[Server] Error en multicast_send_user_list: {e}")


def multicast_publisher_loop():

    while True:
        try:
            multicast_send_user_list()
        except Exception as e:
            print(f"[Server] Error en multicast_publisher_loop: {e}")
        time.sleep(5)
def broadcast_group_message(message_data):

    try:
        group_name = message_data.get('group_name')
        sender = message_data.get('from')

        member_list = []
        with groups_lock:
            member_list = groups.get(group_name, {}).get('members', [])

        with clients_lock:
            for member in member_list:
                if member != sender and member in clients:
                    try:
                        clients[member][0].sendall((json.dumps(message_data) + "END_JSON").encode('utf-8'))
                    except Exception as e:
                        print(f"[Server] Error reenviando msg de grupo a {member}: {e}")

    except Exception as e:
        print(f"[Server] Error procesando mensaje de grupo: {e}")

def handle_client(connection, address):

    print(f"[Server] Nueva conexión desde {address}")
    username = None
    buffer = b""
    msg_type = None
    try:
        while True:
            data = connection.recv(BUFFER_SIZE)
            if not data:
                break

            buffer += data

            while b'END_JSON' in buffer:
                msg_str_bytes, buffer = buffer.split(b'END_JSON', 1)
                msg_str = msg_str_bytes.decode('utf-8')

                if not msg_str.strip():
                    continue

                message_data = json.loads(msg_str)
                msg_type = message_data.get('type')

                if msg_type == 'register':
                    username = message_data['username']
                    p2p_port = message_data['p2p_port']
                    file_port = message_data['file_port']
                    alias = message_data.get('alias', username)
                    avatar = message_data.get('avatar')

                    with clients_lock:
                        if username in clients:
                            connection.sendall((json.dumps({"type": "error", "message": "El nombre de usuario ya existe."}) + "END_JSON").encode('utf-8'))
                            raise Exception(f"Usuario {username} ya existe.")

                        clients[username] = (connection, address[0], p2p_port, file_port, alias, avatar)

                    print(f"[Server] Usuario '{username}' (Alias: '{alias}') registrado. Chat P2P: {address[0]}:{p2p_port}, Archivos: {address[0]}:{file_port}")

                    broadcast_full_list()
                    multicast_send_user_list()

                elif msg_type == 'create_group':
                    if not username: continue
                    group_name = message_data.get('group_name')
                    members = message_data.get('members', [])
                    avatar = message_data.get('avatar')

                    if username not in members:
                        members.append(username)

                    with groups_lock:
                        if group_name in groups:
                            existing_members = groups[group_name].get('members', [])
                            for m in members:
                                if m not in existing_members:
                                    existing_members.append(m)
                        else:
                            groups[group_name] = {
                                "members": members,
                                "avatar": avatar
                            }

                    print(f"[Server] Grupo '{group_name}' creado/actualizado por {username}.")

                    broadcast_full_list()
                    multicast_send_user_list()

                elif msg_type == 'group_message':
                    if not username: continue
                    broadcast_group_message(message_data)

                elif msg_type == 'quit':
                    break

            if msg_type == 'quit':
                break

    except json.JSONDecodeError:
        print(f"[Server] Error decodificando JSON de {address}")
    except socket.error as e:
        print(f"[Server] Socket error con {address}: {e}")
    except Exception as e:
        print(f"[Server] Error con {address}: {e}")

    finally:
        with clients_lock:
            if username and username in clients:
                del clients[username]

        connection.close()
        print(f"[Server] Conexión con {address} (Usuario: {username}) cerrada.")

        if username:
            broadcast_full_list()
            multicast_send_user_list()

def main():
    threading.Thread(target=multicast_publisher_loop, daemon=True).start()

    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    try:
        server_socket.bind((HOST, PORT))
        server_socket.listen(10)
        print(f"[Server] Servidor escuchando en {HOST}:{PORT}...")

        while True:
            try:
                connection, address = server_socket.accept()

                client_thread = threading.Thread(target=handle_client, args=(connection, address))
                client_thread.daemon = True
                client_thread.start()

            except Exception as e:
                print(f"[Server] Error aceptando conexión: {e}")

    except OSError as e:
        print(f"[Server] No se pudo iniciar el servidor. ¿El puerto {PORT} ya está en uso? Error: {e}")
    except KeyboardInterrupt:
        print("\n[Server] Apagando servidor...")
    finally:
        server_socket.close()
        print("[Server] Servidor apagado.")

if __name__ == "__main__":
    main()
