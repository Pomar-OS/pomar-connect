[🇧🇷 Português](README.md) · 🇺🇸 English

# Pomar Connect to Server

Easy access to network servers and shares (SMB, SFTP, FTP, WebDAV, NFS), with favorites and automatic reconnection.

Part of **[Pomar OS](https://github.com/Pomar-OS/pomar-os)**, which brings the Mac way of working to any computer running Ubuntu 24.04, especially old Macs. Development happens in `pomar-os`; this repository is a copy synced on every release, for anyone who wants to study or reuse just this program. The interface is in Brazilian Portuguese (in Pomar OS this app is called **Conectar ao Servidor**).

![Connect to Server](https://raw.githubusercontent.com/Pomar-OS/pomar-os/main/docs/imagens/conectar-ao-servidor.webp)

## What it does

- ⌘K in Celeiro or from Colheita; Favorites and Recents
- Finds the servers on your network by itself (Avahi and NetBIOS)
- Passwords are kept in the system keychain (KWallet), never in the address
- "Reconnect at login" maps the share to ~/Servidores/<name>

## Shortcuts

| Shortcut | What it does |
|---|---|
| ⌘K | connect to server |

## Use

The easiest way is to install the whole of Pomar OS: see the [install guide](https://github.com/Pomar-OS/pomar-os/blob/main/docs/INSTALL.en.md).

To study or run just this program on Ubuntu 24.04 with KDE Plasma 5, the code is in `src/` (with `src/comum/`, the library shared by the apps). Dependencies for each app are listed in step `75-macos.sh` of pomar-os.

The names shown on screen come from the brand package (`src/comum/marca.py`).

## Tests

The `teste_*.py` files run headless (`QT_QPA_PLATFORM=offscreen`) with fake data and services.

## License and authors

GPL-3.0. Created by **Alan Grossi** and **Claude** (Anthropic), 2026.

