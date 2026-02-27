import socket
import threading
import json
import queue
import os
import sys
import time
import pathlib
import hashlib
import hmac
import io
import base64
import struct
from tkinter import (
    Tk, Toplevel, Frame, Listbox, Text, Entry, Button, Scrollbar,
    PanedWindow, Label, StringVar, messagebox, filedialog,
    END, NORMAL, DISABLED, SINGLE, Canvas
)
from tkinter import ttk

try:
    from PIL import Image, ImageTk, ImageDraw
    PIL_INSTALLED = True
except ImportError:
    PIL_INSTALLED = False


SERVER_PORT = 9090
BUFFER_SIZE = 4096
MCAST_GRP = '239.255.0.1'
MCAST_PORT = 50000
FILE_CHUNK_SIZE = 1024 * 1024
FILE_ENCRYPTION_KEY = "superclave"

EMOJI_MAP = {
    ":)": "😊",
    ":(": "😞",
    ":D": "😃",
    ":P": "😛",
    "<3": "💗",
    ";)": "😉",
    ":O": "😮",
    "B)": "😎",
}

TEXT_ENCRYPTION_KEY = "ProyectoFinalSeguridad"

def _vigenere_shift_for(c: str) -> int:
    ASCII_MIN, ASCII_MAX = 32, 126
    ALPHABET_SIZE = ASCII_MAX - ASCII_MIN + 1
    v = ord(c)
    if v < ASCII_MIN or v > ASCII_MAX:
        v = (v % ALPHABET_SIZE) + ASCII_MIN
    return v - ASCII_MIN

def v_enc(data: bytes, key: str) -> bytes:
    if not key: return data
    output = bytearray()
    key_len = len(key)
    for i, byte in enumerate(data):
        shift = _vigenere_shift_for(key[i % key_len])
        encrypted_byte = (byte + shift) % 256
        output.append(encrypted_byte)
    return bytes(output)

def v_dec(data: bytes, key: str) -> bytes:
    if not key: return data
    output = bytearray()
    key_len = len(key)
    for i, byte in enumerate(data):
        shift = _vigenere_shift_for(key[i % key_len])
        decrypted_byte = (byte - shift + 256) % 256
        output.append(decrypted_byte)
    return bytes(output)


def kdf(password, nonce_hex):

    nonce = bytes.fromhex(nonce_hex)
    base = hashlib.pbkdf2_hmac("sha256", password.encode(), b"p2p-salt-"+nonce, 100_000, dklen=64)
    return base[:32], base[32:]

def kstream(enc_key, nonce_hex, seq, length):

    nonce = bytes.fromhex(nonce_hex)
    out = bytearray()
    c = 0
    while len(out) < length:
        out.extend(hashlib.sha256(enc_key + nonce + seq.to_bytes(8,"big") + c.to_bytes(4,"big")).digest())
        c += 1
    return bytes(out[:length])

def enc_chunk(enc_key, nonce_hex, seq, data):

    ks = kstream(enc_key, nonce_hex, seq, len(data))
    return bytes(a ^ b for a,b in zip(data, ks))

def mac_chunk(mac_key, seq, cipher):

    msg = seq.to_bytes(8,"big") + len(cipher).to_bytes(4,"big") + cipher
    return hmac.new(mac_key, msg, hashlib.sha256).digest()


class ChatClient:
    def __init__(self, username, alias, server_host, gui_instance, avatar_b64=None):
        self.username = username
        self.alias = alias
        self.server_host = server_host
        self.gui = gui_instance
        self.avatar_b64 = avatar_b64
        self.queue = queue.Queue()

        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)


        self.server_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.p2p_chat_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.p2p_chat_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.p2p_file_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.p2p_file_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.p2p_chat_port = 0
        self.p2p_file_port = 0

        self.peer_send_sockets = {}
        self.p2p_lock = threading.Lock()

        self.running = True

    def start(self):
        try:
            self.start_p2p_servers()

            self.server_socket.connect((self.server_host, SERVER_PORT))

            server_thread = threading.Thread(target=self.listen_to_server, daemon=True)
            server_thread.start()
            threading.Thread(target=self.listen_multicast, daemon=True).start()

            reg_payload = json.dumps({
                "type": "register",
                "username": self.username,
                "p2p_port": self.p2p_chat_port,
                "file_port": self.p2p_file_port,
                "alias": self.alias,
                "avatar": self.avatar_b64
            })
            self.server_socket.sendall((reg_payload + "END_JSON").encode('utf-8'))

            print(f"[Cliente] Hilos de red iniciados.")
            print(f"[Cliente] Escuchando Chat P2P en el puerto {self.p2p_chat_port}.")
            print(f"[Cliente] Escuchando Archivos P2P en el puerto {self.p2p_file_port}.")

        except ConnectionRefusedError:
            self.queue.put({"type": "error", "message": f"No se pudo conectar al servidor en {self.server_host}:{SERVER_PORT}"})
        except Exception as e:
            self.queue.put({"type": "error", "message": f"Error al iniciar: {e}"})

    def start_p2p_servers(self):

        self.p2p_chat_socket.bind(('0.0.0.0', 0))
        self.p2p_chat_port = self.p2p_chat_socket.getsockname()[1]
        self.p2p_chat_socket.listen(10)

        self.p2p_file_port = self.p2p_chat_port + 1
        try:
            self.p2p_file_socket.bind(('0.0.0.0', self.p2p_file_port))
        except OSError as e:
            print(f"Advertencia: El puerto {self.p2p_file_port} está en uso ({e}). Intentando con +2.")
            self.p2p_file_port += 1
            try:
                self.p2p_file_socket.bind(('0.0.0.0', self.p2p_file_port))
            except OSError as e2:
                print(f"Error fatal: No se pueden bindear los puertos de chat y archivos. {e2}")
                self.queue.put({"type": "error", "message": f"Error de socket: {e2}"})
                return

        self.p2p_file_socket.listen(10)

        p2p_chat_thread = threading.Thread(target=self.p2p_chat_listen_loop, daemon=True)
        p2p_chat_thread.start()

        p2p_file_thread = threading.Thread(target=self.p2p_file_listen_loop, daemon=True)
        p2p_file_thread.start()

    def p2p_chat_listen_loop(self):

        while self.running:
            try:
                conn, addr = self.p2p_chat_socket.accept()
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                print(f"[P2P Chat] Conexión entrante de {addr}")
                handler_thread = threading.Thread(target=self.handle_peer_chat_connection, args=(conn, addr), daemon=True)
                handler_thread.start()
            except socket.error:
                break

    def p2p_file_listen_loop(self):

        while self.running:
            try:
                conn, addr = self.p2p_file_socket.accept()
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                print(f"[P2P File] Conexión entrante de {addr}")
                handler_thread = threading.Thread(target=self.handle_peer_file_connection, args=(conn, addr), daemon=True)
                handler_thread.start()
            except socket.error:
                break

    def listen_to_server(self):

        buffer = b""
        while self.running:
            try:
                data = self.server_socket.recv(BUFFER_SIZE)
                if not data:
                    self.queue.put({"type": "error", "message": "Desconectado del servidor."})
                    break

                buffer += data

                while b'END_JSON' in buffer:
                    try:
                        json_str, buffer = buffer.split(b'END_JSON', 1)
                        message = json.loads(json_str.decode('utf-8'))

                        if message.get('type') == 'full_list_update':
                            self.queue.put(message)
                        elif message.get('type') == 'group_message':
                            self.queue.put(message)
                        elif message.get('type') == 'error':
                            self.queue.put(message)
                            if "ya existe" in message.get('message', ''):
                                self.running = False

                    except json.JSONDecodeError:
                        print(f"[Cliente] Error decodificando JSON del servidor: {json_str.decode('utf-8')}")
                        buffer = b""
                    except Exception as e:
                        print(f"[Cliente] Error procesando buffer del servidor: {e}")
                        buffer = b""

            except socket.error:
                if self.running:
                    self.queue.put({"type": "error", "message": "Error de conexión con el servidor."})
                break

    def listen_multicast(self):

        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            except OSError:
                pass
            
            sock.bind(('', MCAST_PORT))
            
            try:
                probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                probe.connect((self.server_host, SERVER_PORT))
                local_ip = probe.getsockname()[0]
                probe.close()
            except Exception:
                local_ip = '0.0.0.0'
            mreq = struct.pack('=4s4s', socket.inet_aton(MCAST_GRP), socket.inet_aton(local_ip))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            sock.settimeout(1.0)
            
            while self.running:
                    try:
                        data, _ = sock.recvfrom(65535)
                        message = json.loads(data.decode('utf-8'))
                        if message.get('type') == 'user_list':
                            self.queue.put({"type": "user_list", "users": message.get("users", {})})
                            try:
                                self.server_socket.sendall((json.dumps({"type":"get_full_list"}) + "END_JSON").encode('utf-8'))
                            except Exception:
                                pass
                    except socket.timeout:
                        continue
                    except Exception as e:
                        print(f"[Cliente] Error en listen_multicast: {e}")
                        break
        except Exception as e:
            print(f"[Cliente] Falló la suscripción multicast: {e}")

    def handle_peer_chat_connection(self, connection, address):

        peer_username = None
        buffer = b""

        try:
            while self.running:
                data = connection.recv(BUFFER_SIZE)
                if not data:
                    break

                buffer += data

                while b'END_JSON' in buffer:
                    try:
                        meta_str, buffer = buffer.split(b'END_JSON', 1)
                        meta_data = json.loads(meta_str.decode('utf-8'))

                        peer_username = meta_data.get('from', peer_username)
                        msg_type = meta_data.get('type')

                        if msg_type == 'text':
                            encrypted_message = meta_data.get('message', '')
                            encrypted_bytes = encrypted_message.encode('latin-1')
                            decrypted_bytes = v_dec(encrypted_bytes, TEXT_ENCRYPTION_KEY)
                            message = decrypted_bytes.decode('utf-8')

                            self.queue.put({
                                "type": "p2p_text",
                                "from": peer_username,
                                "message": message
                            })

                    except json.JSONDecodeError:
                        break
        except (ConnectionResetError, OSError) as e:
            winerr = getattr(e, 'winerror', None)
            if getattr(self, 'running', True) and winerr not in (10054, 10053):
                print(f"[P2P Chat] Socket error con {address}: {e}")
        finally:
            connection.close()
            print(f"[P2P Chat] Conexión cerrada con {address}")
    def _recv_exact(self, conn, n):

            buf = bytearray()
            while len(buf) < n:
                chunk = conn.recv(n - len(buf))
                if not chunk:
                    raise ConnectionError("Conexión cerrada inesperadamente")
                buf.extend(chunk)
            return bytes(buf)

    def handle_peer_file_connection(self, conn, addr):

        from_user = None
        try:
            meta_len_bytes = self._recv_exact(conn, 4)
            meta_len = int.from_bytes(meta_len_bytes, "big")
            meta_bytes = self._recv_exact(conn, meta_len)
            meta = json.loads(meta_bytes.decode('utf-8'))

            name = meta["name"]
            size = int(meta["size"])
            nonce = meta["nonce"]

            from_user = meta.get("from_user")

            enc_key, mac_key = kdf(FILE_ENCRYPTION_KEY, nonce)

            save_dir = "received_files"
            pathlib.Path(save_dir).mkdir(parents=True, exist_ok=True)

            tmp_path = os.path.join(save_dir, name + ".part")
            final_path = os.path.join(save_dir, name)

            recv_bytes = 0
            seq_expected = 0

            self.queue.put({
                "type": "info", "from": "Sistema",
                "message": f"Recibiendo archivo '{name}' de {from_user or 'Desconocido'}...",
                "chat_id": from_user
            })

            with open(tmp_path, "wb") as f:
                while True:
                    seq_bytes = self._recv_exact(conn, 8)
                    seq = int.from_bytes(seq_bytes, "big")

                    len_bytes = self._recv_exact(conn, 4)
                    length = int.from_bytes(len_bytes, "big")

                    if seq == (2**64 - 1) and length == 0:
                        break

                    cipher = self._recv_exact(conn, length)
                    tag = self._recv_exact(conn, 32)

                    calc_tag = mac_chunk(mac_key, seq, cipher)
                    if not hmac.compare_digest(tag, calc_tag):
                        raise ValueError("HMAC (MAC) inválido. Archivo corrupto o clave incorrecta.")

                    if seq != seq_expected:
                        raise ValueError("Secuencia de archivo fuera de orden.")

                    plain = enc_chunk(enc_key, nonce, seq, cipher)
                    f.write(plain)

                    recv_bytes += len(plain)
                    seq_expected += 1

            if recv_bytes == size:
                os.replace(tmp_path, final_path)
                self.queue.put({
                    "type": "info", "from": "Sistema",
                    "message": f"Archivo '{name}' recibido y guardado en {final_path}.",
                    "chat_id": from_user
                })
                try:
                    self.queue.put({"type":"file_received","chat_id": from_user, "filename": name, "filepath": final_path})
                except Exception:
                    pass
            else:
                os.remove(tmp_path)
                raise Exception(f"Recepción de archivo incompleta. Esperados {size}, recibidos {recv_bytes}")

        except Exception as e:
            print(f"[P2P File] Error recibiendo archivo: {e}")

            self.queue.put({
                "type": "error",
                "message": f"Error al recibir archivo: {e}",
                "chat_id": from_user
            })
        finally:
            conn.close()

    def get_p2p_chat_socket(self, recipient_username, user_data):

        with self.p2p_lock:
            if recipient_username in self.peer_send_sockets:
                return self.peer_send_sockets[recipient_username]

            try:
                ip = user_data['ip']
                port = user_data['p2p_port']

                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.connect((ip, port))

                self.peer_send_sockets[recipient_username] = sock
                return sock

            except Exception as e:
                print(f"[P2P Chat] Error conectando con {recipient_username} en {ip}:{port}: {e}")
                self.queue.put({"type": "error", "message": f"No se pudo conectar con {recipient_username}."})
                return None

    def send_p2p_message(self, recipient_username, user_data, message):

        sock = self.get_p2p_chat_socket(recipient_username, user_data)
        if not sock:
            return

        encrypted_bytes = v_enc(message.encode('utf-8'), TEXT_ENCRYPTION_KEY)
        encrypted_message = encrypted_bytes.decode('latin-1')

        payload = json.dumps({
            "type": "text",
            "from": self.username,
            "message": encrypted_message
        })

        try:
            sock.sendall((payload + 'END_JSON').encode('utf-8'))
        except socket.error as e:
            print(f"[P2P Chat] Error enviando msg a {recipient_username}: {e}")
            with self.p2p_lock:
                if recipient_username in self.peer_send_sockets:
                    del self.peer_send_sockets[recipient_username]
            self.queue.put({"type": "error", "message": f"Se perdió la conexión con {recipient_username}."})

    def send_file(self, recipient_username, user_data, filepath):

        ip = user_data['ip']
        file_port = user_data['file_port']

        try:
            size = os.path.getsize(filepath)
            name = os.path.basename(filepath)
            nonce = hashlib.sha256(f"{time.time_ns()}-{name}-{size}".encode()).digest()[:8].hex()
            enc_key, mac_key = kdf(FILE_ENCRYPTION_KEY, nonce)

            meta = {
                "name": name, "size": size, "chunk": FILE_CHUNK_SIZE, "nonce": nonce,
                "from_user": self.username
            }
            meta_bytes = json.dumps(meta).encode('utf-8')

            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.settimeout(10)
            s.connect((ip, file_port))

            s.sendall(len(meta_bytes).to_bytes(4,"big") + meta_bytes)

            sent_bytes = 0
            seq = 0

            self.queue.put({
                "type": "info", "from": "Sistema",
                "message": f"Enviando '{name}' a {recipient_username}...",
                "chat_id": recipient_username
            })

            with open(filepath, "rb") as f:
                while True:
                    chunk = f.read(FILE_CHUNK_SIZE)
                    if not chunk:
                        break

                    cipher = enc_chunk(enc_key, nonce, seq, chunk)
                    tag = mac_chunk(mac_key, seq, cipher)

                    header = seq.to_bytes(8,"big") + len(cipher).to_bytes(4,"big")
                    s.sendall(header + cipher + tag)

                    sent_bytes += len(chunk)
                    seq += 1

            s.sendall((2**64 - 1).to_bytes(8,"big") + (0).to_bytes(4,"big"))

            self.queue.put({
                "type": "info", "from": "Sistema",
                "message": f"Archivo '{name}' enviado a {recipient_username}.",
                "chat_id": recipient_username
            })
            try:
                self.queue.put({"type":"file_sent","chat_id": recipient_username, "filename": name})
            except Exception:
                pass

        except Exception as e:
            print(f"[P2P File] Error enviando archivo: {e}")
            self.queue.put({
                "type": "error",
                "message": f"Error al enviar archivo: {e}",
                "chat_id": recipient_username
            })
        finally:
            if 's' in locals():
                s.close()


    def send_group_message(self, group_name, message):

        payload = json.dumps({
            "type": "group_message",
            "from": self.username,
            "group_name": group_name,
            "message": message
        })
        try:
            self.server_socket.sendall((payload + "END_JSON").encode('utf-8'))
        except socket.error as e:
            self.queue.put({"type": "error", "message": "Error al enviar mensaje de grupo."})

    def create_group(self, group_name, members, avatar_b64):

        payload = json.dumps({
            "type": "create_group",
            "group_name": group_name,
            "members": members,
            "avatar": avatar_b64
        })
        try:
            self.server_socket.sendall((payload + "END_JSON").encode('utf-8'))
            self.queue.put({"type": "info", "from": "Sistema", "message": f"Solicitud para crear grupo '{group_name}' enviada."})
        except socket.error as e:
            self.queue.put({"type": "error", "message": "Error al crear grupo."})

    def stop(self):

        self.running = False
        try:
            self.server_socket.sendall((json.dumps({"type": "quit"}) + "END_JSON").encode('utf-8'))
        except socket.error:
            pass

        self.server_socket.close()
        self.p2p_chat_socket.close()
        self.p2p_file_socket.close()

        with self.p2p_lock:
            for sock in self.peer_send_sockets.values():
                sock.close()

        print("[Cliente] Sockets cerrados. Saliendo.")


class ChatGUI:

    def _open_path(self, path):
        import os, sys, subprocess
        try:
            if sys.platform.startswith('win'):
                os.startfile(path)
            elif sys.platform.startswith('darwin'):
                subprocess.Popen(['open', path])
            else:
                subprocess.Popen(['xdg-open', path])
        except Exception:
            pass

    def __init__(self, root):
        self.root = root
        self.root.title("WazzApp")
        self.root.geometry("800x600")
        self.root.minsize(600, 400)
        self.root.protocol("WM_DELETE_WINDOW", self.on_quit)


        self.client_logic = None
        self.current_chat_target = None
        self.users_data = {}
        self.groups_data = {}
        self.chat_histories = {}
        self.chat_list_widgets = {}
        self.unread_chats = set()
        self.system_chat_id = "Sistema"

        self.avatar_b64 = None
        self.my_photo_image = None
        self.avatar_cache = {}
        self.group_avatar_b64 = None
        self.group_avatar_preview = None

        if not PIL_INSTALLED:
            self.root.withdraw()
            messagebox.showerror(
                "Error de Dependencia",
                "No se encontró la biblioteca 'Pillow' (PIL).\n\n"
                "Por favor, instálala ejecutando:\n"
                "pip install Pillow\n\n"
                "El programa se cerrará."
            )
            sys.exit(1)

        self.create_login_window()

        try:
            img = Image.new('RGB', (40, 40), color = 'grey')
            self.default_avatar = ImageTk.PhotoImage(img)
        except Exception as e:
            print(f"Error cargando imagen placeholder: {e}")
            self.default_avatar = None

    def _b64_to_photo(self, b64_string, size=(40,40)):

        if not b64_string:
            return None
        try:
            data = base64.b64decode(b64_string)
            img = Image.open(io.BytesIO(data))

            return self.create_circular_photoimage(img)

        except Exception as e:
            print(f"Error decodificando avatar: {e}")
            return None

    def create_circular_photoimage(self, pil_image):


        size = (40, 40)
        pil_image = pil_image.resize(size, Image.Resampling.LANCZOS)

        mask = Image.new('L', size, 0)
        draw = ImageDraw.Draw(mask)
        draw.ellipse((0, 0) + size, fill=255)

        output = Image.new('RGBA', size)

        output.paste(pil_image, (0, 0), mask=mask)

        return ImageTk.PhotoImage(output)

    def create_login_window(self):
        self.login_window = Toplevel(self.root)
        self.login_window.title("Inicio de Sesión")

        window_width = 300
        window_height = 350

        try:
            self.login_window.update_idletasks()
            screen_width = self.login_window.winfo_screenwidth()
            screen_height = self.login_window.winfo_screenheight()
        except Exception:
            screen_width = 1024
            screen_height = 768

        x_pos = (screen_width // 2) - (window_width // 2)
        y_pos = (screen_height // 2) - (window_height // 2)

        self.login_window.geometry(f"{window_width}x{window_height}+{x_pos}+{y_pos}")

        self.login_window.minsize(window_width, window_height)

        self.login_window.transient(self.root)
        self.login_window.grab_set()

        self.login_window.attributes('-topmost', True)
        self.root.withdraw()

        frame = ttk.Frame(self.login_window, padding=10)
        frame.pack(expand=True, fill='both')

        ttk.Label(frame, text="Servidor IP:").pack(pady=5)
        self.server_ip_var = StringVar(value="127.0.0.1")
        ttk.Entry(frame, textvariable=self.server_ip_var).pack(fill='x', padx=5)

        ttk.Label(frame, text="Nombre de Usuario:").pack(pady=5)
        self.username_var = StringVar()
        ttk.Entry(frame, textvariable=self.username_var).pack(fill='x', padx=5)

        ttk.Label(frame, text="Alias (Nombre a mostrar):").pack(pady=5)
        self.alias_var = StringVar()
        ttk.Entry(frame, textvariable=self.alias_var).pack(fill='x', padx=5)

        self.avatar_login_label = ttk.Label(frame, text="Sin avatar seleccionado")
        self.avatar_login_label.pack(pady=5)

        ttk.Button(frame, text="Seleccionar Avatar", command=self.select_avatar_login).pack(pady=5)

        ttk.Button(frame, text="Conectar", command=self.handle_login).pack(pady=10)

        self.login_window.protocol("WM_DELETE_WINDOW", self.on_quit)

    def select_avatar_login(self):

        path = filedialog.askopenfilename(
            parent=self.login_window,
            filetypes=[("Imágenes", "*.png;*.jpg;*.jpeg")]
        )
        if not path:
            return

        try:
            img = Image.open(path).convert("RGB")

            buf = io.BytesIO()
            img_resized = img.resize((40, 40), Image.Resampling.LANCZOS)
            img_resized.save(buf, format="PNG")
            self.avatar_b64 = base64.b64encode(buf.getvalue()).decode('utf-8')

            self.my_photo_image = self.create_circular_photoimage(img)

            self.avatar_login_label.config(image=self.my_photo_image, text="")
        except Exception as e:
            messagebox.showerror("Error de Imagen", f"No se pudo cargar la imagen: {e}", parent=self.login_window)

    def handle_login(self):
        server_ip = self.server_ip_var.get().strip()
        username = self.username_var.get().strip()
        alias = self.alias_var.get().strip()

        if not server_ip or not username or not alias:
            messagebox.showerror("Error", "Todos los campos son obligatorios.", parent=self.login_window)
            return

        self.my_alias = alias

        self.client_logic = ChatClient(username, alias, server_ip, self, self.avatar_b64)
        self.client_logic.start()

        self.login_window.destroy()
        self.root.deiconify()

        self.create_main_ui()
        self.process_queue()

    def _add_file_bubble(self, chat_id, direction, title, filepath=None):

        try:
            is_mine = (direction == 'out')
            if is_mine:
                bg_color = "#DCF8C6"
                fg_color = "#000000"
                anchor = "e"
            else:
                bg_color = "#FFFFFF"
                fg_color = "#000000"
                anchor = "w"

            row = ttk.Frame(self.chat_bubble_frame, style='Chat.TFrame')
            row.pack(fill='x', pady=(4, 0))

            holder = ttk.Frame(row, style='Chat.TFrame')
            holder.pack(anchor=anchor, padx=10)

            cont = Frame(holder, background=bg_color, highlightbackground=bg_color, highlightcolor=bg_color)
            cont.pack(anchor=anchor)

            icon = Label(cont, text='📎', background=bg_color, foreground=fg_color)
            icon.grid(row=0, column=0, sticky='w', padx=(10,0), pady=10)

            lbl = Label(cont, text=title, wraplength=450, background=bg_color, foreground=fg_color, justify='left')
            lbl.grid(row=0, column=1, padx=(6,10), pady=10, sticky='w')

            if filepath:
                btns = Frame(cont, background=bg_color)
                btns.grid(row=1, column=0, columnspan=2, sticky='w', padx=10, pady=(0,10))
                def _open_file():
                    self._open_path(filepath)
                def _open_folder():
                    folder = os.path.dirname(filepath) if os.path.isfile(filepath) else filepath
                    self._open_path(folder)
                ttk.Button(btns, text='Abrir', command=_open_file).pack(side='left', padx=(0,6))
                ttk.Button(btns, text='Carpeta', command=_open_folder).pack(side='left')

            self.root.after(10, self.scroll_to_bottom)
        except Exception as e:
            print(f"[GUI] Error dibujando burbuja de archivo: {e}")

    def create_main_ui(self):
        self.main_pane = PanedWindow(self.root, orient='horizontal', sashrelief='raised')
        self.main_pane.pack(expand=True, fill='both')

        left_frame = ttk.Frame(self.main_pane, width=200)
        left_frame.pack_propagate(False)

        my_profile_frame = ttk.Frame(left_frame, style='Header.TFrame')
        my_profile_frame.pack(fill='x')

        my_avatar = self.my_photo_image or self.default_avatar
        self.my_avatar_label = ttk.Label(my_profile_frame, image=my_avatar, background='#EDEDED')
        self.my_avatar_label.pack(side='left', padx=10, pady=5)
        self.my_name_label = ttk.Label(my_profile_frame, text=self.my_alias, font=("Arial", 12, "bold"), background='#EDEDED')
        self.my_name_label.pack(side='left', fill='x', expand=True, pady=5)
        ttk.Separator(left_frame, orient='horizontal').pack(fill='x')

        ttk.Label(left_frame, text="Chats", font=("Arial", 12, "bold")).pack(pady=5)

        style = ttk.Style()
        style.configure('ChatList.TFrame', background='white')
        style.configure('ChatList.TLabel', background='white')
        style.configure('ChatListSelected.TFrame', background='#0078D7')
        style.configure('ChatListSelected.TLabel', background='#0078D7', foreground='white')
        style.configure('Custom.TButton', foreground='black', background='#F0F0F0')

        chat_list_container = ttk.Frame(left_frame)
        chat_list_container.pack(expand=True, fill='both', padx=5)

        self.chat_list_canvas = Canvas(chat_list_container, bg="white", highlightthickness=0)
        self.chat_list_scrollbar = ttk.Scrollbar(chat_list_container, command=self.chat_list_canvas.yview)
        self.chat_list_frame = ttk.Frame(self.chat_list_canvas, style='ChatList.TFrame')

        self.chat_list_canvas.configure(yscrollcommand=self.chat_list_scrollbar.set)

        self.chat_list_scrollbar.pack(side='right', fill='y')
        self.chat_list_canvas.pack(side='left', fill='both', expand=True)

        self.chat_list_canvas_window = self.chat_list_canvas.create_window((0,0), window=self.chat_list_frame, anchor="nw")

        self.chat_list_frame.bind("<Configure>", self.on_chat_list_frame_configure)
        self.chat_list_canvas.bind("<Configure>", self.on_chat_list_canvas_resize)
        self.chat_list_canvas.bind('<Enter>', lambda e: self.chat_list_canvas.bind_all('<MouseWheel>', self.on_left_pane_mousewheel))
        self.chat_list_canvas.bind('<Leave>', lambda e: self.chat_list_canvas.unbind_all('<MouseWheel>'))

        ttk.Button(left_frame, text="Crear Grupo", command=self.show_create_group_window, style='Custom.TButton').pack(fill='x', padx=5, pady=5)
        self.main_pane.add(left_frame, width=200)

        right_frame = ttk.Frame(self.main_pane)
        self.chat_header = ttk.Frame(right_frame, style='Header.TFrame')
        ttk.Style().configure('Header.TFrame', background='#EDEDED')
        self.chat_avatar_label = ttk.Label(self.chat_header, image=self.default_avatar)
        self.chat_avatar_label.pack(side='left', padx=10, pady=5)
        self.chat_with_label = ttk.Label(self.chat_header, text="Seleccione un chat", font=("Arial", 12, "bold"), background='#EDEDED')
        self.chat_with_label.pack(side='left', fill='x', expand=True)
        self.chat_header.pack(fill='x')

        style.configure('Chat.TFrame', background='#ECE5DD')

        chat_area_frame = ttk.Frame(right_frame)
        chat_area_frame.pack(expand=True, fill='both')

        self.canvas = Canvas(chat_area_frame, bg="#ECE5DD")
        self.scrollbar = ttk.Scrollbar(chat_area_frame, command=self.canvas.yview)
        self.chat_bubble_frame = ttk.Frame(self.canvas, style='Chat.TFrame')
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)
        self.canvas_window = self.canvas.create_window((0,0), window=self.chat_bubble_frame, anchor="nw")
        self.chat_bubble_frame.bind("<Configure>", self.on_frame_configure)
        self.canvas.bind("<Configure>", self.on_canvas_resize)
        self.canvas.bind('<Enter>', lambda e: self.canvas.bind_all('<MouseWheel>', self.on_mousewheel))
        self.canvas.bind('<Leave>', lambda e: self.canvas.unbind_all('<MouseWheel>'))

        input_frame = ttk.Frame(right_frame, height=40)
        input_frame.pack(fill='x', pady=5, padx=5)
        input_frame.pack_propagate(False)

        self.attach_button = ttk.Button(input_frame, text="📎", width=3, command=self.on_attach_file, style='Custom.TButton')
        self.attach_button.pack(side='left', padx=5)

        self.emoji_button = ttk.Button(input_frame, text="😀", width=3, command=self.show_emoji_selector, style='Custom.TButton')
        self.emoji_button.pack(side='left', padx=5)

        self.message_entry = Entry(input_frame, font=("Arial", 10), bd=1, relief='solid', background='white', foreground='black', insertbackground='black')
        self.message_entry.pack(side='left', fill='x', expand=True)

        self.send_button = ttk.Button(input_frame, text="Enviar", command=self.on_send_message, style='Custom.TButton')
        self.send_button.pack(side='right', padx=5)
        self.message_entry.bind("<Return>", self.on_send_message)

        self.main_pane.add(right_frame)

    def on_chat_select(self, chat_id):


        if self.current_chat_target and self.current_chat_target in self.chat_list_widgets:
            old_widget = self.chat_list_widgets[self.current_chat_target]
            old_widget.config(style='ChatList.TFrame')
            for child in old_widget.winfo_children():
                child.config(style='ChatList.TLabel')

        if chat_id in self.chat_list_widgets:
            new_widget = self.chat_list_widgets[chat_id]
            new_widget.config(style='ChatListSelected.TFrame')
            for child in new_widget.winfo_children():
                if child.cget("text") == "●":
                    child.config(style='ChatListSelected.TLabel', foreground='white')
                else:
                    child.config(style='ChatListSelected.TLabel')

        self.current_chat_target = chat_id

        for widget in self.chat_bubble_frame.winfo_children():
            widget.destroy()

        chat_id_to_load = chat_id
        selected_avatar = self.default_avatar

        if chat_id.startswith("group:"):
            group_name = chat_id.split(":", 1)[1]
            self.chat_with_label.config(text=f"Grupo: {group_name}")
            avatar_b64 = self.groups_data.get(group_name, {}).get('avatar')
            selected_avatar = self.avatar_cache.get(chat_id) or self.default_avatar

        else:
            username = chat_id
            self.chat_with_label.config(text=self.users_data[username]['alias'])
            avatar_b64 = self.users_data[username].get('avatar')
            selected_avatar = self.avatar_cache.get(chat_id) or self.default_avatar

        self.chat_avatar_label.config(image=selected_avatar)

        if chat_id_to_load and chat_id_to_load in self.unread_chats:
            self.unread_chats.discard(chat_id_to_load)
            self.update_lists(self.users_data, self.groups_data)

        if chat_id_to_load:
            history = self.chat_histories.get(chat_id_to_load, [])
            for item_tuple in history:
                if len(item_tuple) == 4:
                    sender, message, tag, metadata = item_tuple
                else:
                    sender, message, tag = item_tuple
                    metadata = None

                if metadata and metadata.get("type") == "file_in":
                    self._add_file_bubble(chat_id_to_load, 'in', message, metadata.get("filepath"))
                elif metadata and metadata.get("type") == "file_out":
                    self._add_file_bubble(chat_id_to_load, 'out', message, None)
                else:
                    self.add_message_to_display(sender, message, tag)


    def on_frame_configure(self, event=None):

        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def on_mousewheel(self, event):

        if event.delta:
            self.canvas.yview_scroll(int(-1*(event.delta/120)), "units")
        else:
            if event.num == 5:
                self.canvas.yview_scroll(1, "units")
            elif event.num == 4:
                self.canvas.yview_scroll(-1, "units")

    def on_canvas_resize(self, event):

        canvas_width = event.width
        self.canvas.itemconfigure(self.canvas_window, width=canvas_width)

    def on_chat_list_frame_configure(self, event=None):

        self.chat_list_canvas.configure(scrollregion=self.chat_list_canvas.bbox("all"))

    def on_chat_list_canvas_resize(self, event):

        canvas_width = event.width
        self.chat_list_canvas.itemconfigure(self.chat_list_canvas_window, width=canvas_width)

    def on_left_pane_mousewheel(self, event):

        if event.delta:
            self.chat_list_canvas.yview_scroll(int(-1*(event.delta/120)), "units")
        else:
            if event.num == 5:
                self.chat_list_canvas.yview_scroll(1, "units")
            elif event.num == 4:
                self.chat_list_canvas.yview_scroll(-1, "units")

    def scroll_to_bottom(self):

        self.canvas.yview_moveto(1.0)

    def on_send_message(self, event=None):
        message = self.message_entry.get().strip()
        if not message or not self.current_chat_target:
            return

        if self.current_chat_target == self.client_logic.username:
            self.store_and_add_message(self.system_chat_id, ("Sistema", "No puedes enviarte mensajes a ti mismo.", 'system_message'))
            self.message_entry.delete(0, END)
            return

        processed_message = message
        for sign, emoji in EMOJI_MAP.items():
            processed_message = processed_message.replace(sign, emoji)

        self.store_and_add_message(self.current_chat_target, ("Tú", processed_message, 'own_message'))

        if self.current_chat_target.startswith("group:"):
            group_name = self.current_chat_target.split(":", 1)[1]
            self.client_logic.send_group_message(group_name, processed_message)
        else:
            recipient = self.current_chat_target
            if recipient in self.users_data:
                user_data = self.users_data[recipient]
                self.client_logic.send_p2p_message(recipient, user_data, message)

        self.message_entry.delete(0, END)

    def on_attach_file(self):
        if not self.current_chat_target or self.current_chat_target.startswith("group:"):
            messagebox.showinfo("Info", "La transferencia de archivos solo está disponible en chats 1-a-1.", parent=self.root)
            return

        if self.current_chat_target == self.client_logic.username:
            messagebox.showinfo("Info", "No puedes enviarte archivos a ti mismo.", parent=self.root)
            return

        filepath = filedialog.askopenfilename(parent=self.root, title="Seleccionar archivo para enviar")
        if not filepath:
            return

        recipient = self.current_chat_target
        user_data = self.users_data[recipient]

        thread = threading.Thread(
            target=self.client_logic.send_file,
            args=(recipient, user_data, filepath),
            daemon=True
        )
        thread.start()

    def show_emoji_selector(self):


        self.emoji_window = Toplevel(self.root)
        self.emoji_window.title("Emojis")
        self.emoji_window.resizable(False, False)
        self.emoji_window.attributes('-topmost', True)

        self.emoji_window.update_idletasks()
        btn_x = self.emoji_button.winfo_rootx()
        btn_y = self.emoji_button.winfo_rooty()
        self.emoji_window.geometry(f"+{btn_x}+{btn_y - 250}")

        frame = ttk.Frame(self.emoji_window, padding=5)
        frame.pack(fill='both', expand=True)

        row_num = 0
        col_num = 0
        for code, emoji in EMOJI_MAP.items():
            btn = ttk.Button(
                frame,
                text=emoji,
                width=3,
                command=lambda e=emoji: self.insert_emoji(e)
            )
            btn.grid(row=row_num, column=col_num, padx=2, pady=2, sticky='nsew')

            col_num += 1
            if col_num > 5:
                col_num = 0
                row_num += 1


        self.emoji_window.focus_set()


    def show_create_group_window(self):
        other_users = {u: d for u, d in self.users_data.items() if u != self.client_logic.username}
        if not other_users:
            messagebox.showinfo("Info", "No hay otros usuarios conectados para crear un grupo.", parent=self.root)
            return

        self.group_window = Toplevel(self.root)
        self.group_window.title("Crear Grupo")

        self.group_avatar_b64 = None

        ttk.Label(self.group_window, text="Nombre del Grupo:").pack(pady=5, padx=10)
        self.group_name_entry = ttk.Entry(self.group_window)
        self.group_name_entry.pack(fill='x', padx=10)

        avatar_frame = ttk.Frame(self.group_window)
        self.group_avatar_label = ttk.Label(avatar_frame, text="Sin avatar")
        if self.default_avatar:
            self.group_avatar_label.config(image=self.default_avatar)
        self.group_avatar_label.pack(side='left', padx=(10, 5), pady=5)
        ttk.Button(avatar_frame, text="Seleccionar Avatar", command=self.select_group_avatar).pack(side='left', padx=5, pady=5)
        avatar_frame.pack()

        ttk.Label(self.group_window, text="Seleccionar Miembros:").pack(pady=5, padx=10)
        self.group_members_listbox = Listbox(self.group_window, selectmode='multiple')

        for username, data in other_users.items():
            self.group_members_listbox.insert(END, f"{data['alias']} ({username})")

        self.group_members_listbox.pack(fill='both', expand=True, padx=10, pady=5)
        ttk.Button(self.group_window, text="Crear", command=self.on_create_group).pack(pady=10)

    def select_group_avatar(self):

        path = filedialog.askopenfilename(
            parent=self.group_window,
            filetypes=[("Imágenes", "*.png;*.jpg;*.jpeg")]
        )
        if not path:
            return

        try:
            img = Image.open(path).convert("RGB")

            buf = io.BytesIO()
            img_resized = img.resize((40, 40), Image.Resampling.LANCZOS)
            img_resized.save(buf, format="PNG")
            self.group_avatar_b64 = base64.b64encode(buf.getvalue()).decode('utf-8')

            self.group_avatar_preview = self.create_circular_photoimage(img)

            self.group_avatar_label.config(image=self.group_avatar_preview, text="")
        except Exception as e:
            messagebox.showerror("Error de Imagen", f"No se pudo cargar la imagen: {e}", parent=self.group_window)

    def on_create_group(self):
        group_name = self.group_name_entry.get().strip()
        if not group_name:
            messagebox.showerror("Error", "El nombre del grupo es obligatorio.", parent=self.group_window)
            return

        selections = self.group_members_listbox.curselection()
        if not selections:
            messagebox.showerror("Error", "Debe seleccionar al menos un miembro.", parent=self.group_window)
            return

        members_usernames = []
        for i in selections:
            item_text = self.group_members_listbox.get(i)
            username = item_text.rsplit(" (", 1)[1].strip(")")
            members_usernames.append(username)

        members_usernames.append(self.client_logic.username)

        self.client_logic.create_group(group_name, members_usernames, self.group_avatar_b64)

        self.group_window.destroy()

        self.group_avatar_b64 = None
        self.group_avatar_preview = None

    def process_queue(self):
        try:
            while not self.client_logic.queue.empty():
                msg = self.client_logic.queue.get_nowait()

                msg_type = msg.get('type')

                if msg_type == 'full_list_update':
                    self.update_lists(msg.get('users', {}), msg.get('groups', {}))

                elif msg_type == 'file_sent':
                    chat_id = msg.get('chat_id')
                    fname = msg.get('filename')
                    title = f"Archivo enviado: {fname}"
                    metadata = {"type": "file_out", "filepath": None}
                    self.store_and_add_message(chat_id, ("Sistema", title, 'system_message'), metadata=metadata)

                elif msg_type == 'file_received':
                    chat_id = msg.get('chat_id')
                    fname = msg.get('filename')
                    fpath = msg.get('filepath')
                    title = f"Archivo recibido: {fname}"
                    metadata = {"type": "file_in", "filepath": fpath}
                    self.store_and_add_message(chat_id, ("Sistema", title, 'system_message'), metadata=metadata)

                elif msg_type == 'user_list':
                    self.update_lists(msg.get('users', {}), self.groups_data)

                elif msg_type == 'p2p_text':
                    sender = msg.get('from')
                    message = msg.get('message')

                    for sign, emoji in EMOJI_MAP.items():
                        message = message.replace(sign, emoji)

                    sender_alias = self.users_data.get(sender, {}).get('alias', sender)
                    self.store_and_add_message(sender, (sender_alias, message, 'peer_message'))

                elif msg_type == 'group_message':
                    group_name = msg.get('group_name')
                    chat_target = f"group:{group_name}"
                    sender_alias = self.users_data.get(msg['from'], {}).get('alias', msg['from'])
                    message = msg.get('message')

                    if msg['from'] != self.client_logic.username:
                        self.store_and_add_message(chat_target, (sender_alias, message, 'peer_message'))

                elif msg_type == 'info' or msg_type == 'error':
                    sender = msg.get('from', 'Sistema')
                    message = msg.get('message')
                    chat_id = msg.get('chat_id', self.system_chat_id)

                    self.store_and_add_message(chat_id, (sender, message, 'system_message'))

                    if msg_type == 'error' and (chat_id == self.system_chat_id or chat_id == self.current_chat_target):
                        messagebox.showerror("Error", msg.get('message'), parent=self.root)
                        if "ya existe" in msg.get('message', ''):
                            self.on_quit()

        except queue.Empty:
            pass
        except Exception as e:
            print(f"[GUI] Error procesando cola: {e}")

        if self.client_logic and self.client_logic.running:
            self.root.after(100, self.process_queue)

    def update_lists(self, users, groups):

        for widget in self.chat_list_frame.winfo_children():
            widget.destroy()
        self.chat_list_widgets = {}

        self.users_data = users
        self.groups_data = groups
        my_username = self.client_logic.username

        def _create_chat_item(chat_id, display_name, avatar_b64):
            is_selected = (chat_id == self.current_chat_target)
            style_prefix = 'ChatListSelected' if is_selected else 'ChatList'

            item_frame = ttk.Frame(self.chat_list_frame, style=f'{style_prefix}.TFrame')
            item_frame.pack(fill='x', expand=True)

            if chat_id not in self.avatar_cache:
                loaded_avatar = self._b64_to_photo(avatar_b64)
                self.avatar_cache[chat_id] = loaded_avatar or self.default_avatar
            avatar_img = self.avatar_cache[chat_id]

            avatar_label = ttk.Label(item_frame, image=avatar_img, style=f'{style_prefix}.TLabel')
            avatar_label.pack(side='left', padx=10, pady=5)

            name_label = ttk.Label(item_frame, text=display_name, style=f'{style_prefix}.TLabel', font=("Arial", 10))
            name_label.pack(side='left', fill='x', expand=True, padx=(0, 10))

            if chat_id in self.unread_chats:
                unread_dot = ttk.Label(item_frame, text="●", foreground="#0078D7", style=f'{style_prefix}.TLabel')
                unread_dot.pack(side='right', padx=(0, 10))
                dot_widget = unread_dot
            else:
                dot_widget = None

            self.chat_list_widgets[chat_id] = item_frame

            widgets_to_bind = [item_frame, avatar_label, name_label]
            if dot_widget:
                widgets_to_bind.append(dot_widget)

            for w in widgets_to_bind:
                w.bind("<Button-1>", lambda e, c_id=chat_id: self.on_chat_select(c_id))


        sorted_users = sorted(users.items(), key=lambda item: item[1]['alias'])
        for username, data in sorted_users:
            if username == my_username:
                continue

            display_name = data['alias']
            avatar = data.get('avatar')
            _create_chat_item(username, display_name, avatar)

        sorted_groups = sorted(self.groups_data.keys())
        for group_name in sorted_groups:
            chat_id = f"group:{group_name}"
            display_name = f"{group_name} (grupo)"
            avatar = self.groups_data[group_name].get('avatar')
            _create_chat_item(chat_id, display_name, avatar)


    def add_message_to_display(self, sender, message, tag):

        try:
            is_mine = (tag == 'own_message')
            is_system = (tag == 'system_message')

            if is_system:
                bg = "#FEFDEB"
                fg = "#54656F"
                anchor = "center"
                justify = "center"
            elif is_mine:
                bg = "#DCF8C6"
                fg = "#000000"
                anchor = "e"
                justify = "right"
            else:
                bg = "#FFFFFF"
                fg = "#000000"
                anchor = "w"
                justify = "left"

            row = ttk.Frame(self.chat_bubble_frame, style='Chat.TFrame')
            row.pack(fill='x', pady=(1, 2) if is_system else (4, 0))

            holder = ttk.Frame(row, style='Chat.TFrame')
            holder.pack(anchor=anchor, padx=10, pady=0 if is_system else (0, 4))

            if not is_mine and not is_system and self.current_chat_target.startswith("group:"):
                author_label = ttk.Label(
                    holder,
                    text=sender,
                    font=("Arial", 9, "bold"),
                    foreground="#005C4B"
                )
                author_label.pack(anchor='w')

            bubble = ttk.Label(
                holder,
                text=message,
                background=bg,
                foreground=fg,
                padding=8 if is_system else 10,
                wraplength=450,
                justify=justify,
                font=("Arial", 10)
            )
            bubble.pack(anchor='e' if is_mine else 'w')

            self.root.after(10, self.scroll_to_bottom)

        except Exception as e:
            print(f"[GUI] Error añadiendo burbuja: {e}")

    def store_and_add_message(self, chat_id, line_tuple, metadata=None):

        if not chat_id:
            chat_id = self.system_chat_id

        if chat_id not in self.chat_histories:
            self.chat_histories[chat_id] = []

        self.chat_histories[chat_id].append(line_tuple + (metadata,))

        is_current_chat = (chat_id == self.current_chat_target)

        if is_current_chat:
            sender, message, tag = line_tuple

            if metadata and metadata.get("type") == "file_in":
                self._add_file_bubble(chat_id, 'in', message, metadata.get("filepath"))
            elif metadata and metadata.get("type") == "file_out":
                self._add_file_bubble(chat_id, 'out', message, None)
            else:
                self.add_message_to_display(sender, message, tag)
        else:
            if chat_id != self.system_chat_id:
                self.unread_chats.add(chat_id)
                self.update_lists(self.users_data, self.groups_data)

    def on_quit(self):
        try:
            if getattr(self, 'client_logic', None):
                try:
                    with self.client_logic.p2p_lock:
                        for s in list(self.client_logic.peer_send_sockets.values()):
                            try:
                                s.shutdown(socket.SHUT_RDWR)
                            except Exception:
                                pass
                            try:
                                s.close()
                            except Exception:
                                pass
                        self.client_logic.peer_send_sockets.clear()
                except Exception:
                    pass
                try:
                    self.client_logic.stop()
                except Exception:
                    pass
        except Exception:
            pass
        for win_name in ('emoji_window', 'group_window', 'login_window'):
            try:
                win = getattr(self, win_name, None)
                if win and win.winfo_exists():
                    win.destroy()
            except Exception:
                pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def insert_emoji(self, emoji):
        try:
            self.message_entry.focus_set()
            self.message_entry.insert('insert', emoji)
        finally:
            if hasattr(self, 'emoji_window') and self.emoji_window.winfo_exists():
                self.emoji_window.destroy()

if __name__ == "__main__":
    try:
        root = Tk()
        app = ChatGUI(root)
        root.mainloop()
    except KeyboardInterrupt:
        print("\n[Cliente] Saliendo...")
        if 'app' in locals() and app:
            app.on_quit()
