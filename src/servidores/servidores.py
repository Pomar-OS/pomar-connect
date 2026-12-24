#!/usr/bin/python3
"""Servidores: “Conectar ao Servidor” (⌘K) do macOS, a Rede do Finder e unidades mapeadas.

- Endereços smb://, sftp://, ftp://, dav(s)://, nfs:// e afp://; só o nome do servidor vira smb://;
  \\\\servidor\\pasta (estilo Windows) também é aceito.
- Favoritos (+) e Recentes (relógio). Autenticação como no Mac: Convidado ou Usuário registrado,
  com “Lembrar esta senha nas Chaves” (aqui as Chaves são a KWallet, pelo Secret Service).
- Com vários compartilhamentos no servidor, pergunta quais montar. A montagem é do GVFS
  (/run/user/UID/gvfs/…), que qualquer programa enxerga como pasta comum.
- Cada compartilhamento conectado ganha um atalho estável em ~/Servidores/<compartilhamento em servidor>.
- “Reconectar ao iniciar a sessão”: `--reconectar` (iniciado pela sessão) monta os mapeados com as
  senhas salvas e fica de olho no NetworkManager para remontar quando a rede volta.

Este programa nunca grava senhas: elas vão direto ao GVFS, que as guarda nas Chaves se pedido.
"""
import getpass
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import quote, unquote, urlsplit

from PyQt5.QtCore import QObject, QPointF, QRectF, QSize, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PyQt5.QtWidgets import (QAction, QApplication, QButtonGroup, QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QMenu, QPushButton, QRadioButton, QVBoxLayout, QWidget,
                             QGridLayout, QAbstractItemView)

__version__ = '1.0.0'
AZUL = QColor(10, 132, 255)
VERMELHO = QColor(255, 69, 58)
ESQUEMAS = ('smb', 'sftp', 'ftp', 'ftps', 'dav', 'davs', 'nfs', 'afp')
APELIDOS = {'ssh': 'sftp', 'http': 'dav', 'https': 'davs', 'webdav': 'dav', 'webdavs': 'davs', 'cifs': 'smb'}
# Pastas do GVFS que são de rede (as outras, como mtp: e gphoto2:, são de celulares e câmeras)
TIPOS_REDE = ('smb-share', 'sftp', 'ftp', 'ftps', 'dav', 'davs', 'nfs', 'afp-volume')
MDNS = {'_smb._tcp': 'smb', '_sftp-ssh._tcp': 'sftp', '_webdav._tcp': 'dav', '_webdavs._tcp': 'davs',
        '_afpovertcp._tcp': 'afp', '_nfs._tcp': 'nfs', '_ftp._tcp': 'ftp'}
PREFERENCIA = ['smb', 'afp', 'nfs', 'sftp', 'davs', 'dav', 'ftp']
PORTAS_PADRAO = {'smb': 445, 'sftp': 22, 'ftp': 21, 'dav': 80, 'davs': 443, 'afp': 548, 'nfs': 2049}
MAX_RECENTES = 10


# ---------------------------------------------------------------- endereços

def normalizar(texto):
    """Endereço digitado → URL canônica (esquema, usuário, servidor, porta, caminho). Senha na URL é descartada."""
    t = (texto or '').strip()
    if not t:
        raise ValueError('Digite o endereço do servidor.')
    if t.startswith('\\\\'):
        t = 'smb://' + t[2:].replace('\\', '/')
    if '://' not in t:
        t = 'smb://' + t
    esquema, resto = t.split('://', 1)
    esquema = APELIDOS.get(esquema.lower(), esquema.lower())
    if esquema not in ESQUEMAS:
        raise ValueError(f'O protocolo “{esquema}” não é aceito. Use smb, sftp, ftp, dav, davs, nfs ou afp.')
    s = urlsplit(esquema + '://' + resto)
    try:
        host, porta = s.hostname, s.port
    except ValueError:
        raise ValueError('A porta do endereço não é válida.') from None
    if not host:
        raise ValueError('O endereço não tem o nome do servidor.')
    rede = (quote(unquote(s.username), safe='') + '@' if s.username else '') + (f'[{host}]' if ':' in host else host)
    if porta and porta != PORTAS_PADRAO.get(esquema):
        rede += f':{porta}'
    caminho = re.sub('/+', '/', s.path).rstrip('/')
    return f'{esquema}://{rede}{caminho}'


def partes(url):
    s = urlsplit(url)
    return {'esquema': s.scheme, 'usuario': unquote(s.username) if s.username else '', 'host': s.hostname or '',
            'porta': s.port, 'caminho': unquote(s.path)}


def com_usuario(url, usuario):
    s = urlsplit(url)
    rede = s.netloc.rsplit('@', 1)[-1]
    if usuario:
        rede = quote(usuario, safe='') + '@' + rede
    return f'{s.scheme}://{rede}{s.path}'


def compartilhamento(url):
    p = partes(url)
    pedacos = [x for x in p['caminho'].split('/') if x]
    return pedacos[0] if pedacos and p['esquema'] in ('smb', 'afp') else ''


def precisa_escolher(url):
    """smb://servidor e afp://servidor sem compartilhamento: é preciso listar e escolher."""
    return partes(url)['esquema'] in ('smb', 'afp') and not compartilhamento(url)


def nome_exibicao(url):
    p = partes(url)
    pedacos = [x for x in p['caminho'].split('/') if x]
    return f'{pedacos[-1]} em {p["host"]}' if pedacos else p['host']


def uri_gio(url):
    return url if partes(url)['caminho'] else url + '/'


def pasta_gvfs():
    return os.environ.get('MACBOOK_SERVIDORES_GVFS') or f'/run/user/{os.getuid()}/gvfs'


def nome_montagem(pasta):
    """'smb-share:server=nas,share=dados' → ('dados em nas', 'smb-share'); None se não for de rede."""
    tipo, _, resto = os.path.basename(pasta).partition(':')
    if tipo not in TIPOS_REDE:
        return None
    campos = dict(x.split('=', 1) for x in resto.split(',') if '=' in x)
    servidor = unquote(campos.get('server') or campos.get('host') or '?')
    vol = unquote(campos.get('share') or campos.get('volume') or '')
    return (f'{vol} em {servidor}' if vol else servidor), tipo


def montagens():
    """[(nome, caminho)] dos compartilhamentos de rede montados pelo GVFS, em ordem de nome."""
    base = pasta_gvfs()
    try:
        nomes = os.listdir(base)
    except OSError:
        return []
    r = []
    for n in nomes:
        x = nome_montagem(n)
        if x:
            r.append((x[0], os.path.join(base, n)))
    return sorted(r, key=lambda x: x[0].casefold())


def montagem_de(caminho):
    """A pasta de montagem de rede que contém o caminho, ou None."""
    base = pasta_gvfs().rstrip('/') + '/'
    if not caminho or not caminho.startswith(base):
        return None
    raiz = base + caminho[len(base):].split('/', 1)[0]
    return raiz if nome_montagem(raiz) else None


# ---------------------------------------------------------------- favoritos, recentes e mapeados

def pasta_config():
    base = os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config')
    return os.path.join(base, 'macbook-servidores')


class Config:
    """Favoritos, recentes e mapeados em ~/.config/macbook-servidores/servidores.json (sem senhas)."""

    def __init__(self):
        self.arquivo = os.path.join(pasta_config(), 'servidores.json')
        self.dados = {'favoritos': [], 'recentes': [], 'mapeados': []}
        try:
            with open(self.arquivo, encoding='utf-8') as f:
                d = json.load(f)
            for k in self.dados:
                if isinstance(d.get(k), list):
                    self.dados[k] = d[k]
        except (OSError, ValueError):
            pass

    def salvar(self):
        os.makedirs(os.path.dirname(self.arquivo), exist_ok=True)
        tmp = self.arquivo + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(self.dados, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.arquivo)

    def favoritos(self):
        return list(self.dados['favoritos'])

    def favoritar(self, url):
        if url not in self.dados['favoritos']:
            self.dados['favoritos'].append(url)
            self.salvar()

    def desfavoritar(self, url):
        if url in self.dados['favoritos']:
            self.dados['favoritos'].remove(url)
            self.salvar()

    def recentes(self):
        return list(self.dados['recentes'])

    def lembrar(self, url):
        r = [url] + [x for x in self.dados['recentes'] if x != url]
        self.dados['recentes'] = r[:MAX_RECENTES]
        self.salvar()

    def limpar_recentes(self):
        self.dados['recentes'] = []
        self.salvar()

    def mapeados(self):
        return [dict(m) for m in self.dados['mapeados'] if isinstance(m, dict) and m.get('url')]

    def mapeado(self, url):
        return any(m['url'] == url for m in self.mapeados())

    def mapear(self, url, sim=True, convidado=False):
        self.dados['mapeados'] = [m for m in self.mapeados() if m['url'] != url]
        if sim:
            self.dados['mapeados'].append({'url': url, 'convidado': bool(convidado)})
        self.salvar()


# ---------------------------------------------------------------- atalhos em ~/Servidores

def pasta_links():
    return os.environ.get('MACBOOK_SERVIDORES_LINKS') or os.path.expanduser('~/Servidores')


def _nome_arquivo(t):
    return t.replace('/', '∕').strip() or 'servidor'


def criar_link(url, destino):
    """~/Servidores/<compartilhamento em servidor> → destino. Só substitui atalhos, nunca arquivos."""
    base = pasta_links()
    os.makedirs(base, exist_ok=True)
    nome, n = _nome_arquivo(nome_exibicao(url)), 2
    link = os.path.join(base, nome)
    while os.path.lexists(link) and not os.path.islink(link):
        link, n = os.path.join(base, f'{nome} {n}'), n + 1
    if os.path.islink(link):
        if os.readlink(link) == destino:
            return link
        os.remove(link)
    os.symlink(destino, link)
    return link


def remover_links(destino):
    """Apaga os atalhos que apontam para o destino ou para dentro dele (ao ejetar)."""
    base, r = pasta_links(), []
    try:
        nomes = os.listdir(base)
    except OSError:
        return r
    d = destino.rstrip('/')
    for n in nomes:
        c = os.path.join(base, n)
        if os.path.islink(c):
            alvo = os.readlink(c).rstrip('/')
            if alvo == d or alvo.startswith(d + '/'):
                os.remove(c)
                r.append(c)
    return r


def limpar_links(cfg):
    """No início da sessão: atalhos quebrados de compartilhamentos que não são mapeados saem."""
    base = pasta_links()
    mantidos = {_nome_arquivo(nome_exibicao(m['url'])) for m in cfg.mapeados()}
    try:
        nomes = os.listdir(base)
    except OSError:
        return
    for n in nomes:
        c = os.path.join(base, n)
        if os.path.islink(c) and not os.path.exists(c) and os.readlink(c).startswith(pasta_gvfs()) \
                and re.sub(r' \d+$', '', n) not in mantidos:
            os.remove(c)


# ---------------------------------------------------------------- descoberta na rede

def _desescapar_avahi(t):
    b, i = bytearray(), 0
    while i < len(t):
        if t[i] == '\\' and t[i + 1:i + 4].isdigit():
            b.append(int(t[i + 1:i + 4]))
            i += 4
        elif t[i] == '\\' and i + 1 < len(t):
            b += t[i + 1].encode()
            i += 2
        else:
            b += t[i].encode()
            i += 1
    return b.decode('utf-8', 'replace')


def mdns_resolve():
    try:
        with open('/etc/nsswitch.conf', encoding='utf-8') as f:
            return any(l.startswith('hosts:') and 'mdns' in l for l in f)
    except OSError:
        return False


def ler_avahi(texto, proprio=None, por_nome=None):
    """Saída de `avahi-browse -arpt` → [{'nome', 'host', 'urls'}], um por servidor, smb primeiro."""
    proprio = (proprio or socket.gethostname()).lower().split('.')[0]
    por_nome = mdns_resolve() if por_nome is None else por_nome
    achados = {}
    for linha in texto.splitlines():
        c = linha.split(';')
        if len(c) < 9 or c[0] != '=' or c[2] != 'IPv4' or c[4] not in MDNS:
            continue
        esquema, nome, maquina, ip, porta = MDNS[c[4]], _desescapar_avahi(c[3]), c[6], c[7], int(c[8] or 0)
        if maquina.lower().split('.')[0] == proprio:
            continue
        host = maquina if por_nome and maquina else ip
        url = f'{esquema}://{host}' + (f':{porta}' if porta and porta != PORTAS_PADRAO.get(esquema) else '')
        if esquema in ('dav', 'davs'):
            m = re.search(r'"path=([^"]*)"', linha)
            if m and m.group(1).strip('/'):
                url += '/' + m.group(1).strip('/')
        s = achados.setdefault(maquina.lower() or ip, {'nome': nome, 'host': host, 'urls': []})
        if esquema == 'smb':
            s['nome'] = nome        # o nome do serviço SMB é o que o Finder mostra
        if url not in s['urls']:
            s['urls'].append(url)
    for s in achados.values():
        s['urls'].sort(key=lambda u: PREFERENCIA.index(u.split(':', 1)[0]))
    return sorted(achados.values(), key=lambda s: s['nome'].casefold())


def ler_nmblookup(texto):
    """Saída de `nmblookup -T '*'` → [{'nome', 'host', 'urls'}] (servidores SMB antigos, por NetBIOS)."""
    r = []
    for linha in texto.splitlines():
        m = re.match(r'^(?:(\S+), )?(\d+\.\d+\.\d+\.\d+) \*<00>', linha.strip())
        if m:
            nome = m.group(1).split('.')[0] if m.group(1) else m.group(2)
            r.append({'nome': nome, 'host': m.group(2), 'urls': [f'smb://{m.group(2)}']})
    return r


def rodar(cmd, limite):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=limite).stdout
    except (OSError, subprocess.SubprocessError):
        return ''


class Descoberta(QObject):
    """Procura servidores (Bonjour e, se der, NetBIOS) em segundo plano, no máximo uma vez por minuto."""
    mudou = pyqtSignal()
    _unica = None
    INTERVALO = 60

    def __init__(self):
        super().__init__()
        self.servidores, self.quando, self.rodando = [], 0.0, False

    @classmethod
    def instancia(cls):
        if cls._unica is None:
            cls._unica = cls()
        return cls._unica

    def pedir(self, agora=False):
        if self.rodando or (not agora and time.time() - self.quando < self.INTERVALO):
            return False
        self.rodando, self.quando = True, time.time()
        threading.Thread(target=self._trabalho, daemon=True).start()
        return True

    def procurar(self):
        r = ler_avahi(rodar(['avahi-browse', '-a', '-r', '-p', '-t'], 8)) if shutil.which('avahi-browse') else []
        if shutil.which('nmblookup'):
            vistos = {s['host'] for s in r} | {s['nome'].lower() for s in r}
            r += [s for s in ler_nmblookup(rodar(['nmblookup', '-T', '*'], 4))
                  if s['host'] not in vistos and s['nome'].lower() not in vistos]
        return sorted(r, key=lambda s: s['nome'].casefold())

    def _trabalho(self):
        r = self.procurar()
        self.rodando = False
        if r != self.servidores:
            self.servidores = r
            try:
                self.mudou.emit()
            except RuntimeError:
                pass


# ---------------------------------------------------------------- montagem (GVFS)

class Pedido:
    """Pedido de senha do servidor. A resposta vai direto ao GVFS; nada é gravado aqui."""

    def __init__(self, op, mensagem, usuario, dominio, convidado_ok, pede_dominio, salva_ok, gio):
        self.op, self.mensagem, self.usuario, self.dominio = op, mensagem, usuario, dominio
        self.convidado_ok, self.pede_dominio, self.salva_ok, self.gio = convidado_ok, pede_dominio, salva_ok, gio
        self.vezes = 0

    def responder(self, usuario='', senha='', lembrar=False, convidado=False, dominio=''):
        Gio = self.gio
        if convidado:
            self.op.set_anonymous(True)
        else:
            self.op.set_anonymous(False)
            self.op.set_username(usuario)
            self.op.set_password(senha)
            if dominio or self.pede_dominio:
                self.op.set_domain(dominio or self.dominio or '')
            self.op.set_password_save(Gio.PasswordSave.PERMANENTLY if lembrar and self.salva_ok else Gio.PasswordSave.NEVER)
        self.op.reply(Gio.MountOperationResult.HANDLED)

    def cancelar(self):
        self.op.reply(self.gio.MountOperationResult.ABORTED)


class Gvfs:
    """Monta pelo GVFS (Gio). As respostas chegam pelo laço do GLib, que o Qt também roda."""

    def __init__(self):
        import gi
        gi.require_version('Gio', '2.0')
        from gi.repository import Gio, GLib
        self.Gio, self.GLib = Gio, GLib

    def _operacao(self, pedir_senha):
        Gio = self.Gio
        op = Gio.MountOperation()
        estado = {'vezes': 0}

        def pediu(op_, mensagem, usuario, dominio, flags):
            estado['vezes'] += 1
            p = Pedido(op_, mensagem, usuario, dominio, bool(flags & Gio.AskPasswordFlags.ANONYMOUS_SUPPORTED),
                       bool(flags & Gio.AskPasswordFlags.NEED_DOMAIN), bool(flags & Gio.AskPasswordFlags.SAVING_SUPPORTED), Gio)
            p.vezes = estado['vezes']
            # Sem isto, o tratador padrão do Gio responde "não tratado" na hora e a montagem falha
            # antes de o usuário digitar a senha (a resposta aqui pode chegar depois, pela folha).
            op_.stop_emission_by_name('ask-password')
            if pedir_senha:
                pedir_senha(p)
            else:
                p.cancelar()
        op.connect('ask-password', pediu)
        op.connect('ask-question', lambda op_, msg, escolhas: (op_.set_choice(0), op_.reply(Gio.MountOperationResult.HANDLED)))
        return op

    def _erro(self, e):
        Gio = self.Gio
        if e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.FAILED_HANDLED) or \
                e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
            return ''           # o usuário cancelou: sem mensagem
        return e.message

    def caminho(self, url):
        """Pasta local (FUSE) de uma URL já montada, ou None."""
        # A montagem pode ter sido feita sem o usuário na URL (ex.: WebDAV): tenta as duas formas
        for u in dict.fromkeys((url, com_usuario(url, ''))):
            c = self.Gio.File.new_for_uri(uri_gio(u)).get_path()
            if c and os.path.isdir(c) and _na_lista_do_gvfs(c):
                return c
        return None

    def montar(self, url, pedir_senha, pronto):
        """pronto(erro, caminho): erro '' quando deu certo ou quando o usuário cancelou (caminho None)."""
        f = self.Gio.File.new_for_uri(uri_gio(url))

        def fim(f_, r):
            try:
                f_.mount_enclosing_volume_finish(r)
            except self.GLib.Error as e:
                if not e.matches(self.Gio.io_error_quark(), self.Gio.IOErrorEnum.ALREADY_MOUNTED):
                    return pronto(self._erro(e), None)
            c = self.caminho(url)
            pronto('' if c else 'O servidor foi montado, mas a pasta não apareceu (falta o gvfs-fuse?).', c)
        f.mount_enclosing_volume(self.Gio.MountMountFlags.NONE, self._operacao(pedir_senha), None, fim)

    def compartilhamentos(self, url, pedir_senha, pronto):
        """pronto(erro, [nomes]) com os compartilhamentos visíveis de smb://servidor (sem os ocultos, com $).
        nomes None = o usuário cancelou."""
        Gio = self.Gio

        def listar():
            try:
                en = Gio.File.new_for_uri(uri_gio(url)).enumerate_children('standard::name,standard::display-name',
                                                                           Gio.FileQueryInfoFlags.NONE, None)
                nomes = [i.get_display_name() or i.get_name() for i in en]
            except self.GLib.Error as e:
                return pronto(self._erro(e), [])
            pronto('', sorted((n for n in nomes if not n.endswith('$')), key=str.casefold))

        f = Gio.File.new_for_uri(uri_gio(url))

        def fim(f_, r):
            try:
                f_.mount_enclosing_volume_finish(r)
            except self.GLib.Error as e:
                if not e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.ALREADY_MOUNTED):
                    msg = self._erro(e)
                    return pronto(msg, []) if msg else pronto('', None)
            listar()
        f.mount_enclosing_volume(Gio.MountMountFlags.NONE, self._operacao(pedir_senha), None, fim)


def _na_lista_do_gvfs(c):
    """O Gio guarda em cache a montagem por alguns instantes depois de ejetar; a pasta do GVFS não mente."""
    raiz = montagem_de(c)
    try:
        return bool(raiz) and os.path.basename(raiz) in os.listdir(pasta_gvfs())
    except OSError:
        return False


def desmontar(caminho, executar=None):
    """Ejeta pelo `gio mount -u` (aceita a pasta FUSE) e tira os atalhos de ~/Servidores."""
    raiz = montagem_de(caminho) or caminho
    remover_links(raiz)
    if executar:
        return executar('gio', 'mount', '-u', raiz)
    return subprocess.call(['gio', 'mount', '-u', raiz], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0


def abrir_no_finder(caminho):
    prog = shutil.which('arquivos') or shutil.which('xdg-open')
    if prog:
        subprocess.Popen([prog, caminho], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# ---------------------------------------------------------------- visual

def tema_escuro():
    try:
        with open(os.path.expanduser('~/.config/macbook-aparencia')) as f:
            return f.read().strip() == 'escuro'
    except OSError:
        return QApplication.palette().color(QPalette.Window).lightness() < 128


def cor_texto(secundario=False):
    if tema_escuro():
        return QColor(150, 150, 156) if secundario else QColor(235, 235, 240)
    return QColor(110, 110, 116) if secundario else QColor(30, 30, 34)


def simbolo(nome, cor, tam=18):
    """Símbolos no estilo SF Symbols, desenhados (os do tema podem não carregar fora da sessão)."""
    px = QPixmap(tam * 2, tam * 2)
    px.setDevicePixelRatio(2)
    px.fill(Qt.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(tam / 24, tam / 24)
    p.setPen(QPen(cor, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    if nome == 'mais':
        p.drawLine(QPointF(12, 5), QPointF(12, 19))
        p.drawLine(QPointF(5, 12), QPointF(19, 12))
    elif nome == 'menos':
        p.drawLine(QPointF(5, 12), QPointF(19, 12))
    elif nome == 'relogio':
        p.drawEllipse(QRectF(3.5, 3.5, 17, 17))
        p.drawLine(QPointF(12, 7), QPointF(12, 12))
        p.drawLine(QPointF(12, 12), QPointF(15.5, 14))
    elif nome == 'servidor':
        for y in (4, 10, 16):
            p.drawRoundedRect(QRectF(3.5, y, 17, 5), 1.5, 1.5)
            p.setBrush(cor)
            p.drawEllipse(QPointF(7, y + 2.5), .7, .7)
            p.setBrush(Qt.NoBrush)
    elif nome == 'globo':
        p.drawEllipse(QRectF(3, 3, 18, 18))
        p.drawEllipse(QRectF(8, 3, 8, 18))
        p.drawLine(QPointF(3.5, 12), QPointF(20.5, 12))
    elif nome == 'ejetar':
        p.setBrush(cor)
        p.setPen(Qt.NoPen)
        cam = QPainterPath()
        cam.moveTo(12, 5)
        cam.lineTo(19, 13)
        cam.lineTo(5, 13)
        cam.closeSubpath()
        p.drawPath(cam)
        p.drawRoundedRect(QRectF(5, 15.5, 14, 2.6), 1, 1)
    p.end()
    return px


class Fundo(QDialog):
    """Diálogo com fundo pintado à mão (o Kvantum ignora fundo vindo de folha de estilo)."""

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(40, 40, 43) if tema_escuro() else QColor(238, 238, 240))

    def rotulo(self, texto, secundario=False, negrito=False, tam=None):
        r = QLabel(texto)
        r.setWordWrap(True)
        cor = cor_texto(secundario)
        r.setStyleSheet(f'color: {cor.name()};')
        if negrito or tam:
            f = r.font()
            f.setBold(negrito)
            if tam:
                f.setPointSizeF(f.pointSizeF() * tam)
            r.setFont(f)
        return r


class BotaoSimbolo(QPushButton):
    def __init__(self, nome, dica):
        super().__init__()
        self.nome = nome
        self.setToolTip(dica)
        self.setFixedSize(30, 26)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFlat(True)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(.35)
        if self.isDown():
            cam = QPainterPath()
            cam.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)
            p.fillPath(cam, QColor(128, 128, 128, 80))
        p.drawPixmap(6, 4, simbolo(self.nome, cor_texto(), 18))


def botao_azul(texto):
    b = QPushButton(texto)
    b.setDefault(True)
    b.setAutoDefault(True)
    b.setMinimumWidth(96)
    b.setStyleSheet('QPushButton{background:#0A84FF;color:white;border:none;border-radius:6px;padding:5px 14px;}'
                    'QPushButton:disabled{background:rgba(10,132,255,.45);}')
    return b


# ---------------------------------------------------------------- diálogos

class FolhaAutenticacao(Fundo):
    """“Digite seu nome e senha para o servidor”, como a folha do Finder."""

    def __init__(self, servidor, pedido, pai=None):
        super().__init__(pai)
        self.setWindowTitle(f'Conectar a “{servidor}”')
        self.setModal(True)
        self.setMinimumWidth(420)
        cx = QVBoxLayout(self)
        cx.setContentsMargins(22, 20, 22, 16)
        cx.setSpacing(10)
        topo = QHBoxLayout()
        ic = QLabel()
        tema = QIcon.fromTheme('network-workgroup')
        ic.setPixmap(tema.pixmap(56) if not tema.isNull() else simbolo('servidor', cor_texto(), 44))
        ic.setAlignment(Qt.AlignTop)
        topo.addWidget(ic)
        txt = QVBoxLayout()
        txt.addWidget(self.rotulo(f'Digite seu nome e senha para o servidor “{servidor}”.', negrito=True))
        if pedido.vezes > 1:
            txt.addWidget(self.rotulo('Nome ou senha incorretos. Tente novamente.', secundario=True))
        topo.addLayout(txt, 1)
        cx.addLayout(topo)
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.addWidget(self.rotulo('Conectar como:'), 0, 0, Qt.AlignRight)
        self.convidado = QRadioButton('Convidado')
        self.registrado = QRadioButton('Usuário registrado')
        grupo = QButtonGroup(self)
        grupo.addButton(self.convidado)
        grupo.addButton(self.registrado)
        self.registrado.setChecked(True)
        self.convidado.setEnabled(pedido.convidado_ok)
        for r in (self.convidado, self.registrado):
            r.setStyleSheet(f'color: {cor_texto().name()};')
        linha = QHBoxLayout()
        linha.addWidget(self.convidado)
        linha.addWidget(self.registrado)
        linha.addStretch()
        g.addLayout(linha, 0, 1)
        self.r_nome, self.r_senha = self.rotulo('Nome:'), self.rotulo('Senha:')
        g.addWidget(self.r_nome, 1, 0, Qt.AlignRight)
        g.addWidget(self.r_senha, 2, 0, Qt.AlignRight)
        usuario = pedido.usuario or getpass.getuser()
        if pedido.dominio and pedido.pede_dominio and '\\' not in usuario:
            usuario = f'{pedido.dominio}\\{usuario}'
        self.nome = QLineEdit(usuario)
        self.senha = QLineEdit(echoMode=QLineEdit.Password)
        g.addWidget(self.nome, 1, 1)
        g.addWidget(self.senha, 2, 1)
        self.lembrar = QCheckBox('Lembrar esta senha nas Chaves')
        self.lembrar.setChecked(pedido.salva_ok)
        self.lembrar.setEnabled(pedido.salva_ok)
        self.lembrar.setStyleSheet(f'color: {cor_texto().name()};')
        g.addWidget(self.lembrar, 3, 1)
        cx.addLayout(g)
        bt = QHBoxLayout()
        bt.addStretch()
        cancelar = QPushButton('Cancelar')
        cancelar.clicked.connect(self.reject)
        self.ok = botao_azul('Conectar')
        self.ok.clicked.connect(self.accept)
        bt.addWidget(cancelar)
        bt.addWidget(self.ok)
        cx.addLayout(bt)
        self.convidado.toggled.connect(self._modo)
        (self.senha if self.nome.text() else self.nome).setFocus()

    def _modo(self, convidado):
        for w in (self.nome, self.senha, self.lembrar, self.r_nome, self.r_senha):
            w.setEnabled(not convidado)

    def dados(self):
        """(usuario, senha, lembrar, convidado, dominio). DOMINIO\\usuario é separado."""
        nome = self.nome.text().strip()
        dominio = ''
        if '\\' in nome:
            dominio, nome = nome.split('\\', 1)
        return nome, self.senha.text(), self.lembrar.isChecked(), self.convidado.isChecked(), dominio


class DialogoCompartilhamentos(Fundo):
    def __init__(self, servidor, nomes, pai=None):
        super().__init__(pai)
        self.setWindowTitle(f'Volumes em “{servidor}”')
        self.setModal(True)
        self.resize(380, 320)
        cx = QVBoxLayout(self)
        cx.setContentsMargins(20, 18, 20, 14)
        cx.addWidget(self.rotulo(f'Selecione os volumes que deseja montar em “{servidor}”:', negrito=True))
        self.lista = QListWidget()
        self.lista.setIconSize(QSize(18, 18))
        for n in nomes:
            i = QListWidgetItem(QIcon(simbolo('servidor', cor_texto(), 18)), n)
            i.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
            i.setCheckState(Qt.Unchecked)
            self.lista.addItem(i)
        self.lista.itemDoubleClicked.connect(lambda it: (it.setCheckState(Qt.Checked), self.accept()))
        self.lista.itemChanged.connect(lambda _: self.ok.setEnabled(bool(self.escolhidos())))
        cx.addWidget(self.lista, 1)
        bt = QHBoxLayout()
        bt.addStretch()
        cancelar = QPushButton('Cancelar')
        cancelar.clicked.connect(self.reject)
        self.ok = botao_azul('OK')
        self.ok.setEnabled(False)
        self.ok.clicked.connect(self.accept)
        bt.addWidget(cancelar)
        bt.addWidget(self.ok)
        cx.addLayout(bt)

    def escolhidos(self):
        return [self.lista.item(n).text() for n in range(self.lista.count())
                if self.lista.item(n).checkState() == Qt.Checked]


class Conexao(QObject):
    """Do endereço à pasta aberta: lista compartilhamentos, pede senha, monta, cria atalhos e mapeia.
    A senha digitada vive só na memória, durante esta conexão (para não perguntar de novo a cada volume)."""
    terminou = pyqtSignal(list)     # [(url, caminho)]
    falhou = pyqtSignal(str)        # '' = cancelado pelo usuário

    def __init__(self, url, backend, cfg, pai=None, mapear=False):
        super().__init__(pai)
        self.url, self.backend, self.cfg, self.pai, self.mapear = url, backend, cfg, pai, mapear
        self.host = partes(url)['host']
        self.cred = None
        self.dialogo = None
        self.feitos, self.erros, self.fila = [], [], []

    def iniciar(self):
        if precisa_escolher(self.url):
            self.backend.compartilhamentos(self.url, self._pedir, self._listou)
        else:
            self._montar([self.url])

    def _pedir(self, pedido):
        if self.cred and pedido.vezes == 1:
            u, s, lembrar, conv, dom = self.cred
            return pedido.responder(u, s, lembrar, conv, dom)
        f = FolhaAutenticacao(self.host, pedido, self.pai)
        self.dialogo = f

        def fim(r):
            if r == QDialog.Accepted:
                self.cred = f.dados()
                pedido.responder(*self.cred)
            else:
                pedido.cancelar()
            f.senha.clear()
            f.deleteLater()
        f.finished.connect(fim)
        f.open()

    def _listou(self, erro, nomes):
        if nomes is None or erro:
            return self._fim(erro or '')
        if not nomes:
            return self._fim(f'O servidor “{self.host}” não tem compartilhamentos visíveis.')
        base = self.url.rstrip('/')
        if len(nomes) == 1:
            return self._montar([f'{base}/{quote(nomes[0])}'])
        d = DialogoCompartilhamentos(self.host, nomes, self.pai)
        self.dialogo = d

        def fim(r):
            escolhidos = d.escolhidos() if r == QDialog.Accepted else []
            d.deleteLater()
            if escolhidos:
                self._montar([f'{base}/{quote(n)}' for n in escolhidos])
            else:
                self._fim('')
        d.finished.connect(fim)
        d.open()

    def _montar(self, urls):
        self.fila = list(urls)
        self._proximo()

    def _proximo(self):
        if not self.fila:
            return self._fim(None)
        url = self.fila.pop(0)
        self.backend.montar(url, self._pedir, lambda erro, c: self._montou(url, erro, c))

    def _montou(self, url, erro, caminho):
        if caminho:
            if self.cred and not self.cred[3] and self.cred[0]:
                url = com_usuario(url, self.cred[0])   # com o usuário, as Chaves acham a senha na reconexão
            self.feitos.append((url, caminho))
        elif erro:
            self.erros.append(erro)
        else:                                          # cancelado
            self.fila.clear()
        self._proximo()

    def _fim(self, erro):
        self.cred = None
        self.dialogo = None
        if self.feitos:
            self.cfg.lembrar(self.url)
            for url, c in self.feitos:
                try:
                    criar_link(url, c)
                except OSError:
                    pass
                if self.mapear:
                    self.cfg.mapear(url, True, convidado='@' not in urlsplit(url).netloc)
            if self.mapear:
                iniciar_agente()
            self.terminou.emit(self.feitos)
        else:
            if erro is None:
                erro = '\n'.join(self.erros)
            self.falhou.emit(f'Não foi possível conectar ao servidor “{self.host}”.\n{erro}' if erro else '')


def iniciar_agente():
    """Garante o agente de reconexão rodando nesta sessão (ele mesmo sai se já houver outro)."""
    prog = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0].endswith('macbook-servidores') else \
        shutil.which('macbook-servidores')
    if prog and not os.environ.get('MACBOOK_SERVIDORES_SEM_AGENTE'):
        subprocess.Popen([prog, '--reconectar'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)


class DialogoConectar(Fundo):
    """Janela “Conectar ao Servidor” (⌘K)."""
    conectado = pyqtSignal(list)

    def __init__(self, cfg=None, backend=None, pai=None, abrir=None):
        super().__init__(pai)
        self.cfg = cfg or Config()
        self._backend, self.abrir = backend, abrir or abrir_no_finder
        self.conexao = None
        self.setWindowTitle('Conectar ao Servidor')
        self.resize(520, 380)
        cx = QVBoxLayout(self)
        cx.setContentsMargins(20, 18, 20, 16)
        cx.setSpacing(10)
        linha = QHBoxLayout()
        self.endereco = QLineEdit(placeholderText='Endereço do servidor, ex.: smb://nas.local')
        self.endereco.setClearButtonEnabled(True)
        self.endereco.setMinimumHeight(28)
        self.endereco.returnPressed.connect(self.conectar)
        self.b_mais = BotaoSimbolo('mais', 'Adicionar aos Servidores Favoritos')
        self.b_mais.clicked.connect(self.favoritar)
        self.b_recentes = BotaoSimbolo('relogio', 'Servidores Recentes')
        self.b_recentes.clicked.connect(self._menu_recentes)
        linha.addWidget(self.endereco, 1)
        linha.addWidget(self.b_mais)
        linha.addWidget(self.b_recentes)
        cx.addLayout(linha)
        cx.addWidget(self.rotulo('Servidores Favoritos:', secundario=True))
        self.lista = QListWidget()
        self.lista.setIconSize(QSize(18, 18))
        self.lista.setSelectionMode(QAbstractItemView.SingleSelection)
        self.lista.currentItemChanged.connect(lambda i, _: i and self.endereco.setText(i.data(Qt.UserRole)))
        self.lista.itemDoubleClicked.connect(lambda i: (self.endereco.setText(i.data(Qt.UserRole)), self.conectar()))
        self.lista.setContextMenuPolicy(Qt.CustomContextMenu)
        self.lista.customContextMenuRequested.connect(self._menu_favorito)
        cx.addWidget(self.lista, 1)
        baixo = QHBoxLayout()
        self.b_menos = BotaoSimbolo('menos', 'Remover dos Favoritos')
        self.b_menos.clicked.connect(self.desfavoritar)
        baixo.addWidget(self.b_menos)
        self.mapear = QCheckBox('Reconectar ao iniciar a sessão')
        self.mapear.setStyleSheet(f'color: {cor_texto().name()};')
        self.mapear.setToolTip('Monta de novo este servidor ao entrar na sessão e quando a rede volta,\n'
                               'com a senha guardada nas Chaves (como os Itens de Início do Mac).')
        baixo.addWidget(self.mapear)
        baixo.addStretch()
        self.cancelar_b = QPushButton('Cancelar')
        self.cancelar_b.clicked.connect(self.reject)
        self.ok = botao_azul('Conectar')
        self.ok.clicked.connect(self.conectar)
        baixo.addWidget(self.cancelar_b)
        baixo.addWidget(self.ok)
        cx.addLayout(baixo)
        self.aviso = QLabel()
        self.aviso.setWordWrap(True)
        self.aviso.hide()
        cx.addWidget(self.aviso)
        self.addAction(QAction(self, shortcut='Ctrl+W', triggered=self.reject))
        self.preencher()
        r = self.cfg.recentes()
        if r:
            self.endereco.setText(r[0])
            self.endereco.selectAll()

    def backend(self):
        if self._backend is None:
            self._backend = Gvfs()
        return self._backend

    def preencher(self):
        self.lista.clear()
        for u in self.cfg.favoritos():
            i = QListWidgetItem(QIcon(simbolo('servidor', cor_texto(), 18)), u)
            i.setData(Qt.UserRole, u)
            self.lista.addItem(i)
        self.b_menos.setEnabled(self.lista.count() > 0)

    def mostrar_aviso(self, texto, erro=True):
        self.aviso.setText(texto)
        self.aviso.setStyleSheet(f'color: {(VERMELHO if erro else cor_texto(True)).name()};')
        self.aviso.setVisible(bool(texto))

    def _url(self):
        try:
            return normalizar(self.endereco.text())
        except ValueError as e:
            self.mostrar_aviso(str(e))
            return None

    def favoritar(self):
        u = self._url()
        if u:
            self.cfg.favoritar(u)
            self.endereco.setText(u)
            self.preencher()
            self.mostrar_aviso('')

    def desfavoritar(self, item=None):
        i = item or self.lista.currentItem()
        if i:
            self.cfg.desfavoritar(i.data(Qt.UserRole))
            self.preencher()

    def _menu_recentes(self):
        m = QMenu(self)
        r = self.cfg.recentes()
        if not r:
            m.addAction('Nenhum servidor recente').setEnabled(False)
        for u in r:
            m.addAction(QIcon(simbolo('servidor', cor_texto(), 16)), u, lambda u=u: self.endereco.setText(u))
        if r:
            m.addSeparator()
            m.addAction('Limpar Servidores Recentes', self.cfg.limpar_recentes)
        self.menu = m
        m.popup(self.b_recentes.mapToGlobal(self.b_recentes.rect().bottomLeft()))

    def _menu_favorito(self, p):
        i = self.lista.itemAt(p)
        if i:
            m = QMenu(self)
            m.addAction('Conectar', lambda: (self.endereco.setText(i.data(Qt.UserRole)), self.conectar()))
            m.addAction('Remover dos Favoritos', lambda: self.desfavoritar(i))
            m.exec_(self.lista.viewport().mapToGlobal(p))

    def conectar(self):
        u = self._url()
        if not u or self.conexao:
            return
        try:
            b = self.backend()
        except (ImportError, ValueError) as e:
            return self.mostrar_aviso(f'O GVFS não está disponível ({e}). Instale python3-gi e gvfs-backends.')
        self.mostrar_aviso('Conectando…', erro=False)
        self.ok.setEnabled(False)
        self.conexao = Conexao(u, b, self.cfg, self, self.mapear.isChecked())
        self.conexao.terminou.connect(self._ok)
        self.conexao.falhou.connect(self._falhou)
        self.conexao.iniciar()

    def _ok(self, feitos):
        self.conexao = None
        self.ok.setEnabled(True)
        self.conectado.emit(feitos)
        for _, c in feitos[:5]:
            self.abrir(c)
        self.accept()

    def _falhou(self, msg):
        self.conexao = None
        self.ok.setEnabled(True)
        self.mostrar_aviso(msg)


def conectar_direto(url, pai, abrir, cfg=None, backend=None, falhou=None):
    """Clique num servidor da Rede: lista os compartilhamentos e conecta, sem a janela ⌘K."""
    c = Conexao(url, backend or Gvfs(), cfg or Config(), pai)
    c.terminou.connect(lambda feitos: [abrir(x) for _, x in feitos[:5]])
    c.falhou.connect(falhou or (lambda msg: msg and pai and _avisar(pai, msg)))
    c.iniciar()
    return c


def _avisar(pai, msg):
    from PyQt5.QtWidgets import QMessageBox
    QMessageBox.warning(pai, 'Conectar ao Servidor', msg)


# ---------------------------------------------------------------- reconexão (agente da sessão)

def reconectar(cfg, backend, pronto, notificar=None):
    """Monta, em silêncio, os mapeados que não estão montados. pronto([url montada], [url com falha])."""
    limpar_links(cfg)
    pend = [m for m in cfg.mapeados() if not backend.caminho(m['url'])]
    for m in cfg.mapeados():
        c = backend.caminho(m['url'])
        if c:
            criar_link(m['url'], c)
    feitos, falhas = [], []

    def pedir(m):
        def f(pedido):
            if m.get('convidado') and pedido.convidado_ok and pedido.vezes == 1:
                pedido.responder(convidado=True)
            else:
                pedido.cancelar()    # sem senha nas Chaves: não pergunta nada no início da sessão
        return f

    def proximo():
        if not pend:
            if falhas and notificar:
                notificar('Não foi possível reconectar', ', '.join(nome_exibicao(u) for u in falhas))
            return pronto(feitos, falhas)
        m = pend.pop(0)

        def fim(erro, c):
            if c:
                criar_link(m['url'], c)
                feitos.append(m['url'])
            else:
                falhas.append(m['url'])
            proximo()
        backend.montar(m['url'], pedir(m), fim)
    proximo()


def notificar_sistema(titulo, texto):
    if shutil.which('notify-send'):
        subprocess.call(['notify-send', '-a', 'Servidores', '-i', 'network-workgroup', titulo, texto],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def agente(uma_vez=False):
    """--reconectar: monta os mapeados e, se for o único agente, remonta quando a rede volta."""
    import gi
    gi.require_version('Gio', '2.0')
    from gi.repository import Gio, GLib
    if not Config().mapeados():
        return 0
    laco = GLib.MainLoop()
    backend = Gvfs()
    estado = {'rodando': False, 'nm': None, 'conectado': True}

    def rodar_uma(notificar=True):
        if estado['rodando']:
            return False
        estado['rodando'] = True

        def fim(feitos, falhas):
            estado['rodando'] = False
            if uma_vez or estado.get('sem_dono'):
                laco.quit()
        reconectar(Config(), backend, fim, notificar_sistema if notificar else None)
        return False

    def rede_ok():
        nm = estado['nm']
        v = nm.get_cached_property('State') if nm else None
        return v is None or v.unpack() >= 50        # 50 = CONNECTED_LOCAL; 60 site; 70 global

    def mudou(proxy, props, _inv):
        st = props.unpack().get('State')
        if st is None:
            return
        agora = st >= 50
        if agora and not estado['conectado']:
            GLib.timeout_add_seconds(3, rodar_uma)    # dá tempo ao DHCP e ao DNS
        estado['conectado'] = agora

    if not uma_vez:
        try:
            estado['nm'] = Gio.DBusProxy.new_for_bus_sync(Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, None,
                                                          'org.freedesktop.NetworkManager', '/org/freedesktop/NetworkManager',
                                                          'org.freedesktop.NetworkManager', None)
            estado['nm'].connect('g-properties-changed', mudou)
        except GLib.Error:
            estado['nm'] = None
        estado['conectado'] = rede_ok()

        def sem_dono(*_):
            estado['sem_dono'] = True          # já há um agente residente: só monta e sai
            if not estado['rodando']:
                laco.quit()
        Gio.bus_own_name(Gio.BusType.SESSION, 'org.macbook.Servidores.Reconectar', Gio.BusNameOwnerFlags.NONE,
                         None, None, sem_dono)
    if estado['conectado']:
        GLib.idle_add(rodar_uma)
    elif uma_vez:
        return 0
    laco.run()
    return 0


# ---------------------------------------------------------------- programa

def main():
    if '--version' in sys.argv:
        print(f'macbook-servidores {__version__}')
        return 0
    if '--reconectar' in sys.argv:
        return agente('--uma-vez' in sys.argv)
    for k, v in (('XDG_CURRENT_DESKTOP', 'KDE'), ('KDE_FULL_SESSION', 'true'), ('KDE_SESSION_VERSION', '5')):
        os.environ.setdefault(k, v)
    from PyQt5.QtNetwork import QLocalServer, QLocalSocket
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    app = QApplication(sys.argv)
    __import__('importlib.util').util.find_spec('macmenu') and __import__('macmenu').instalar(app)  # menu de texto do Mac
    app.setApplicationName('Conectar ao Servidor')
    app.setDesktopFileName('macbook-servidores')
    app.setWindowIcon(QIcon.fromTheme('network-workgroup'))
    nome = f'macbook-servidores-{os.getuid()}'
    s = QLocalSocket()
    s.connectToServer(nome)
    if s.waitForConnected(300):        # já aberto: só traz para a frente
        s.write(b'mostrar')
        s.flush()
        s.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer(nome)
    srv = QLocalServer()
    srv.listen(nome)
    args = [a for a in sys.argv[1:] if not a.startswith('-')]
    d = DialogoConectar()
    if args:
        d.endereco.setText(args[0])

    def focar():
        if shutil.which('wmctrl'):
            subprocess.call(['wmctrl', '-ia', hex(int(d.winId()))], stderr=subprocess.DEVNULL)
    srv.newConnection.connect(lambda: (srv.nextPendingConnection(), d.raise_(), d.activateWindow(), focar()))
    d.finished.connect(app.quit)
    d.show()
    QTimer.singleShot(250, focar)
    if args:
        QTimer.singleShot(300, d.conectar)
    return app.exec_()


if __name__ == '__main__':
    sys.exit(main())
