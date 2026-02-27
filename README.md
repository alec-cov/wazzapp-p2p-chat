# 💬 WazzApp --- P2P Chat + Group Relay (Python)

Desktop chat application built with **Python + Tkinter**, featuring
peer-to-peer messaging, group relay, LAN discovery via multicast, and
secure file transfer with integrity validation.

This project demonstrates client--server coordination, P2P architecture,
concurrency handling, and basic cryptographic integrity mechanisms.

------------------------------------------------------------------------

## 🚀 Features

### 🔹 Peer-to-Peer Messaging (1:1)

-   Direct TCP communication between clients
-   Emoji shortcut replacement (e.g., `:)`, `<3`)
-   Demo-grade text encryption
-   Real-time UI updates

### 🔹 Group Messaging (Server Relay)

-   Create custom groups
-   Server relays group messages to members
-   Dynamic group list updates

### 🔹 File Transfer (P2P)

-   Chunk-based file transmission
-   Per-chunk HMAC integrity validation
-   Stream encryption (demo-level)
-   Files saved to `received_files/`

### 🔹 LAN Discovery

-   Multicast broadcasting
-   Automatic user list updates
-   Periodic server announcements

### 🔹 Graphical User Interface

-   Tkinter-based desktop UI
-   WhatsApp-style chat layout
-   Avatar support (base64 encoded images)

------------------------------------------------------------------------

## 🧠 Architecture Overview

### Server (`server.py`)

-   Handles user registration (username, alias, avatar)
-   Maintains connected clients registry
-   Broadcasts updated user/group lists
-   Relays group messages
-   Publishes LAN presence via multicast

### Client (`client.py`)

-   Tkinter GUI
-   Connects to server for registration and updates
-   Runs two local TCP servers:
    -   Chat port (auto-assigned)
    -   File transfer port (chat_port + 1)
-   Handles P2P messaging and file reception
-   Listens for multicast updates

------------------------------------------------------------------------

## 🛠 Requirements

-   Python 3.10+
-   Pillow (for avatar image processing)

Install dependencies:

pip install -r requirements.txt

If `requirements.txt` does not exist, create one with:

Pillow\>=10.0.0

------------------------------------------------------------------------

## ⚙️ Setup

### Create virtual environment (recommended)

python -m venv .venv

Activate:

Windows: ..venv`\Scripts`{=tex}`\activate`{=tex}

macOS/Linux: source .venv/bin/activate

------------------------------------------------------------------------

### Install dependencies

pip install -r requirements.txt

------------------------------------------------------------------------

## ▶️ Run the Application

### Start the Server

python server.py

Server runs on: - TCP: 0.0.0.0:9090 - Multicast: 239.255.0.1:50000

### Start One or More Clients

python client.py

Login window requires: - Server IP (use 127.0.0.1 if same machine) -
Username - Alias - Optional avatar image

To test locally: - Open 1 server terminal - Open 2+ client terminals

------------------------------------------------------------------------

## 🔐 Optional Environment Configuration

Windows PowerShell: \$env:WAZZAPP_TEXT_KEY="your-text-key"
\$env:WAZZAPP_FILE_KEY="your-file-key" python client.py

macOS/Linux: export WAZZAPP_TEXT_KEY="your-text-key" export
WAZZAPP_FILE_KEY="your-file-key" python client.py

------------------------------------------------------------------------

## 📂 Project Structure

server.py → Central registry & group relay server client.py → GUI + P2P
communication client received_files/ → Auto-generated received file
directory docs/screenshots/ → Optional project screenshots

------------------------------------------------------------------------

## ⚠️ Limitations

-   Encryption approach is demonstration-level (not production-grade).
-   Multicast discovery may not work across subnets or VPNs.
-   Designed for LAN or local network testing.

------------------------------------------------------------------------

## 🎯 Technical Concepts Demonstrated

-   TCP socket programming
-   Peer-to-peer communication
-   Multicast networking
-   Concurrency (thread handling)
-   File chunk streaming
-   HMAC-based integrity validation
-   GUI event-driven programming (Tkinter)
-   Base64 encoding/decoding
-   Client--server coordination patterns

------------------------------------------------------------------------

## 📌 Purpose

This project was developed for educational and architectural
demonstration purposes, focusing on distributed communication systems
and structured network programming in Python.
