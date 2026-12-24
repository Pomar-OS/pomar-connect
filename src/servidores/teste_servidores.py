#!/usr/bin/env python3
"""Testes do Conectar ao Servidor, sem tela e sem rede: o GVFS e a descoberta são falsos, e a
configuração, os atalhos (~/Servidores) e a pasta do GVFS ficam numa pasta temporária.
Uso: python3 teste_servidores.py [caminho/do/servidores]     SO=trecho filtra; DEPURAR=1 mostra o erro."""
import os
import shutil
import sys
import tempfile
import time
import traceback
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
BASE = Path(tempfile.mkdtemp(prefix='teste-servidores-'))
os.environ['XDG_CONFIG_HOME'] = str(BASE / 'config')
os.environ['MACBOOK_SERVIDORES_LINKS'] = str(BASE / 'Servidores')
os.environ['MACBOOK_SERVIDORES_GVFS'] = str(BASE / 'gvfs')
os.environ['MACBOOK_SERVIDORES_SEM_AGENTE'] = '1'
SRV = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name('servidores.py'))
casos = []


def caso(f):
    casos.append(f)
    return f


def main():
    from PyQt5.QtCore import QTimer, Qt
    from PyQt5.QtWidgets import QApplication, QDialog
    app = QApplication(sys.argv)
    spec = spec_from_file_location('servidores', SRV, loader=SourceFileLoader('servidores', str(SRV)))
    sv = module_from_spec(spec)
    spec.loader.exec_module(sv)
    GVFS = BASE / 'gvfs'
    LINKS = BASE / 'Servidores'

    def esperar(cond, t=2.0):
        fim = time.time() + t
        while time.time() < fim:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return cond()

    def limpar():
        for d in ('config', 'Servidores', 'gvfs'):
            shutil.rmtree(BASE / d, ignore_errors=True)
        GVFS.mkdir(parents=True)

    class PedidoFalso:
        def __init__(self, fim, vezes, convidado_ok=True):
            self.fim, self.vezes, self.mensagem = fim, vezes, 'Senha'
            self.usuario, self.dominio, self.convidado_ok, self.pede_dominio, self.salva_ok = '', '', convidado_ok, False, True

        def responder(self, usuario='', senha='', lembrar=False, convidado=False, dominio=''):
            self.fim(('resposta', usuario, senha, lembrar, convidado, dominio))

        def cancelar(self):
            self.fim(('cancelado',))

    class GvfsFalso:
        """Monta criando pastas como as do GVFS. Senha certa: 'segredo'. Nada sai da memória."""

        def __init__(self, compart=('Dados', 'Fotos', 'IPC$'), exige_senha=True, convidado_ok=True, salvas=()):
            self.compart, self.exige, self.convidado_ok = list(compart), exige_senha, convidado_ok
            self.salvas = set(salvas)       # URLs cuja senha "está nas Chaves"
            self.respostas, self.montagens = [], []

        @staticmethod
        def pasta(url):
            p = sv.partes(url)
            sh = sv.compartilhamento(url)
            nome = f'smb-share:server={p["host"]},share={sh}' if sh else f'{p["esquema"]}:host={p["host"]}'
            resto = '/'.join([x for x in p['caminho'].split('/') if x][1 if sh else 0:])
            return str(GVFS / nome / resto) if resto else str(GVFS / nome)

        def caminho(self, url):
            c = self.pasta(url)
            return c if os.path.isdir(c) else None

        def _autenticar(self, url, pedir, fim):
            if not self.exige or url in self.salvas:
                return fim(True)
            estado = {'vezes': 0}

            def resposta(r):
                self.respostas.append(r)
                if r[0] == 'cancelado':
                    return fim(None)
                if r[4] and self.convidado_ok or r[2] == 'segredo':
                    return fim(True)
                if estado['vezes'] < 3:
                    return pergunta()
                fim(False)

            def pergunta():
                estado['vezes'] += 1
                pedir(PedidoFalso(resposta, estado['vezes'], self.convidado_ok))
            pergunta()

        def montar(self, url, pedir, pronto):
            def fim(ok):
                if ok:
                    os.makedirs(self.pasta(url), exist_ok=True)
                    self.montagens.append(url)
                    pronto('', self.pasta(url))
                else:
                    pronto('' if ok is None else 'Permissão negada', None)
            QTimer.singleShot(0, lambda: self._autenticar(url, pedir, fim))

        def compartilhamentos(self, url, pedir, pronto):
            def fim(ok):
                pronto('', sorted(n for n in self.compart if not n.endswith('$'))) if ok else \
                    pronto('' if ok is None else 'Permissão negada', None if ok is None else [])
            QTimer.singleShot(0, lambda: self._autenticar(url, pedir, fim))

    def responder_folha(con, nome='maria', senha='segredo', convidado=False, lembrar=True):
        assert esperar(lambda: isinstance(con.dialogo, sv.FolhaAutenticacao)), 'a folha de senha não abriu'
        f = con.dialogo
        if convidado:
            f.convidado.setChecked(True)
        else:
            f.nome.setText(nome)
            f.senha.setText(senha)
            f.lembrar.setChecked(lembrar)
        f.ok.click()

    # ------------------------------------------------------------ endereços
    @caso
    def endereco_so_com_o_nome_vira_smb():
        assert sv.normalizar('  nas.local ') == 'smb://nas.local'
        assert sv.normalizar('NAS/Dados/') == 'smb://nas/Dados'
        assert sv.normalizar('\\\\nas\\Dados\\Fotos') == 'smb://nas/Dados/Fotos'

    @caso
    def protocolos_apelidos_e_erros():
        assert sv.normalizar('SSH://srv/home/maria') == 'sftp://srv/home/maria'
        assert sv.normalizar('https://nuvem.exemplo/remote.php/dav') == 'davs://nuvem.exemplo/remote.php/dav'
        assert sv.normalizar('nfs://srv//export//dados') == 'nfs://srv/export/dados'
        for ruim, trecho in (('', 'Digite'), ('gopher://x', 'não é aceito'), ('smb://', 'nome do servidor'),
                             ('smb://nas:abc', 'porta')):
            try:
                sv.normalizar(ruim)
                raise AssertionError(f'aceitou {ruim!r}')
            except ValueError as e:
                assert trecho in str(e), str(e)

    @caso
    def usuario_porta_ipv6_e_senha_descartada():
        assert sv.normalizar('smb://Ana@NAS:445/Dados') == 'smb://Ana@nas/Dados', 'porta padrão deve sumir'
        assert sv.normalizar('sftp://maria:senha123@srv:2222') == 'sftp://maria@srv:2222', 'senha na URL não pode ficar'
        assert sv.normalizar('smb://[fe80::1]/x') == 'smb://[fe80::1]/x'
        assert sv.com_usuario('smb://nas/Dados', 'DOM user') == 'smb://DOM%20user@nas/Dados'
        assert sv.partes('smb://DOM%20user@nas/Dados')['usuario'] == 'DOM user'

    @caso
    def nome_de_exibicao_e_escolha_de_volumes():
        assert sv.nome_exibicao('smb://nas/Dados') == 'Dados em nas'
        assert sv.nome_exibicao('sftp://srv') == 'srv'
        assert sv.precisa_escolher('smb://nas') and sv.precisa_escolher('afp://mac')
        assert not sv.precisa_escolher('smb://nas/Dados') and not sv.precisa_escolher('sftp://srv')
        assert sv.uri_gio('smb://nas') == 'smb://nas/'

    @caso
    def montagens_do_gvfs_so_as_de_rede():
        limpar()
        for n in ('smb-share:server=nas,share=Dados', 'sftp:host=srv,user=maria', 'mtp:host=Celular',
                  'dav:host=localhost,port=8099,ssl=false', 'afp-volume:host=mac,volume=Casa'):
            (GVFS / n).mkdir()
        nomes = [n for n, _ in sv.montagens()]
        assert nomes == ['Casa em mac', 'Dados em nas', 'localhost', 'srv'], nomes
        raiz = str(GVFS / 'smb-share:server=nas,share=Dados')
        assert sv.montagem_de(raiz + '/a/b') == raiz
        assert sv.montagem_de(str(GVFS / 'mtp:host=Celular/x')) is None
        assert sv.montagem_de('/home/maria') is None

    # ------------------------------------------------------------ favoritos, recentes, mapeados
    @caso
    def favoritos_persistem_sem_repetir():
        limpar()
        c = sv.Config()
        c.favoritar('smb://nas/Dados')
        c.favoritar('smb://nas/Dados')
        c.favoritar('sftp://srv')
        c2 = sv.Config()
        assert c2.favoritos() == ['smb://nas/Dados', 'sftp://srv'], c2.favoritos()
        c2.desfavoritar('smb://nas/Dados')
        assert sv.Config().favoritos() == ['sftp://srv']
        assert (BASE / 'config/macbook-servidores/servidores.json').is_file()

    @caso
    def recentes_mais_novo_primeiro_e_no_maximo_dez():
        limpar()
        c = sv.Config()
        for n in range(12):
            c.lembrar(f'smb://h{n}')
        c.lembrar('smb://h5')
        r = sv.Config().recentes()
        assert len(r) == 10 and r[0] == 'smb://h5' and r[1] == 'smb://h11' and r.count('smb://h5') == 1, r
        c.limpar_recentes()
        assert sv.Config().recentes() == []

    @caso
    def configuracao_corrompida_nao_derruba():
        limpar()
        p = BASE / 'config/macbook-servidores'
        p.mkdir(parents=True)
        (p / 'servidores.json').write_text('{isto não é json')
        c = sv.Config()
        assert c.favoritos() == [] and c.mapeados() == []
        c.mapear('smb://ana@nas/Dados')
        assert sv.Config().mapeado('smb://ana@nas/Dados')

    # ------------------------------------------------------------ atalhos
    @caso
    def atalho_criado_substituido_e_sem_pisar_em_arquivo():
        limpar()
        a = GVFS / 'smb-share:server=nas,share=Dados'
        b = GVFS / 'smb-share:server=nas,share=Dados2'
        a.mkdir()
        b.mkdir()
        link = sv.criar_link('smb://nas/Dados', str(a))
        assert link == str(LINKS / 'Dados em nas') and os.readlink(link) == str(a)
        assert sv.criar_link('smb://nas/Dados', str(b)) == link and os.readlink(link) == str(b), 'não trocou o destino'
        os.remove(link)
        (LINKS / 'Dados em nas').write_text('arquivo do usuário')
        l2 = sv.criar_link('smb://nas/Dados', str(a))
        assert l2 == str(LINKS / 'Dados em nas 2') and (LINKS / 'Dados em nas').read_text() == 'arquivo do usuário'

    @caso
    def ejetar_tira_atalho_e_limpeza_preserva_mapeados():
        limpar()
        a = GVFS / 'smb-share:server=nas,share=Dados'
        a.mkdir()
        chamadas = []
        sv.criar_link('smb://nas/Dados', str(a / 'sub'))
        sv.desmontar(str(a / 'sub' / 'x'), lambda *c: chamadas.append(c) or True)
        assert chamadas == [('gio', 'mount', '-u', str(a))], chamadas
        assert not os.path.lexists(LINKS / 'Dados em nas'), 'o atalho ficou depois de ejetar'
        cfg = sv.Config()
        cfg.mapear('smb://ana@nas/Mapeado')
        os.symlink(str(GVFS / 'smb-share:server=nas,share=Mapeado'), LINKS / 'Mapeado em nas')
        os.symlink(str(GVFS / 'smb-share:server=nas,share=Velho'), LINKS / 'Velho em nas')
        os.symlink('/nao/existe', LINKS / 'do usuário')
        sv.limpar_links(cfg)
        assert os.path.lexists(LINKS / 'Mapeado em nas'), 'apagou o atalho de um mapeado'
        assert not os.path.lexists(LINKS / 'Velho em nas'), 'atalho quebrado ficou'
        assert os.path.lexists(LINKS / 'do usuário'), 'mexeu em atalho que não é do GVFS'

    # ------------------------------------------------------------ descoberta
    @caso
    def descoberta_bonjour():
        saida = '\n'.join([
            '+;wlp3s0;IPv4;NAS\\032da\\032Sala;_smb._tcp;local',
            '=;wlp3s0;IPv4;NAS\\032da\\032Sala;_smb._tcp;local;nas.local;10.0.0.5;445;',
            '=;wlp3s0;IPv4;nas;_sftp-ssh._tcp;local;nas.local;10.0.0.5;22;',
            '=;wlp3s0;IPv6;NAS\\032da\\032Sala;_smb._tcp;local;nas.local;fe80::1;445;',
            '=;wlp3s0;IPv4;Nuvem;_webdav._tcp;local;nuvem.local;10.0.0.7;8080;"path=/dav/"',
            '=;wlp3s0;IPv4;Esta\\032m\\195\\161quina;_smb._tcp;local;meu-mac.local;10.0.0.2;445;',
            '=;wlp3s0;IPv4;Roku;_spotify-connect._tcp;local;roku.local;10.0.0.9;4070;',
        ])
        r = sv.ler_avahi(saida, proprio='meu-mac', por_nome=True)
        assert [s['nome'] for s in r] == ['NAS da Sala', 'Nuvem'], r
        assert r[0]['urls'] == ['smb://nas.local', 'sftp://nas.local'], r[0]
        assert r[1]['urls'] == ['dav://nuvem.local:8080/dav'], r[1]
        por_ip = {x['nome']: x['urls'][0] for x in sv.ler_avahi(saida, proprio='x', por_nome=False)}
        assert por_ip['NAS da Sala'] == 'smb://10.0.0.5' and 'Esta máquina' in por_ip, por_ip
        assert sv._desescapar_avahi('Esta\\032m\\195\\161quina') == 'Esta máquina'

    @caso
    def descoberta_netbios_e_fila_por_minuto():
        r = sv.ler_nmblookup('querying * on 10.0.0.255\nfileserver.lan, 10.0.0.8 *<00>\n10.0.0.9 *<00>\n')
        assert [(s['nome'], s['urls'][0]) for s in r] == [('fileserver', 'smb://10.0.0.8'), ('10.0.0.9', 'smb://10.0.0.9')], r
        d = sv.Descoberta()
        d.procurar = lambda: [{'nome': 'NAS', 'host': 'nas', 'urls': ['smb://nas']}]
        sinais = []
        d.mudou.connect(lambda: sinais.append(1))
        assert d.pedir()
        assert esperar(lambda: sinais), 'não avisou'
        assert d.servidores[0]['nome'] == 'NAS'
        assert not d.pedir(), 'buscou de novo antes de um minuto'

    # ------------------------------------------------------------ conexão (interface)
    @caso
    def conectar_escolhendo_volumes_com_senha():
        limpar()
        g, cfg = GvfsFalso(), sv.Config()
        con = sv.Conexao('smb://nas', g, cfg, mapear=True)
        feitos, erros = [], []
        con.terminou.connect(feitos.extend)
        con.falhou.connect(erros.append)
        con.iniciar()
        responder_folha(con)
        assert esperar(lambda: isinstance(con.dialogo, sv.DialogoCompartilhamentos)), 'não perguntou os volumes'
        d = con.dialogo
        nomes = [d.lista.item(n).text() for n in range(d.lista.count())]
        assert nomes == ['Dados', 'Fotos'], f'IPC$ deveria sumir: {nomes}'
        assert not d.ok.isEnabled()
        for n in range(2):
            d.lista.item(n).setCheckState(Qt.Checked)
        d.ok.click()
        assert esperar(lambda: feitos or erros), 'não terminou'
        assert not erros, erros
        assert [u for u, _ in feitos] == ['smb://maria@nas/Dados', 'smb://maria@nas/Fotos'], feitos
        assert sum(1 for r in g.respostas if r[0] == 'resposta') == 3, 'pediu a senha mais de uma vez'
        assert os.path.islink(LINKS / 'Dados em nas') and os.path.islink(LINKS / 'Fotos em nas')
        assert cfg.recentes() == ['smb://nas']
        assert [m['url'] for m in sv.Config().mapeados()] == ['smb://maria@nas/Dados', 'smb://maria@nas/Fotos']
        assert 'segredo' not in (BASE / 'config/macbook-servidores/servidores.json').read_text(), 'senha gravada!'
        assert con.cred is None, 'a senha ficou na memória depois de conectar'

    @caso
    def convidado_e_senha_errada_e_cancelar():
        limpar()
        g = GvfsFalso()
        con = sv.Conexao('smb://nas/Publico', g, sv.Config(), mapear=True)
        feitos, erros = [], []
        con.terminou.connect(feitos.extend)
        con.falhou.connect(erros.append)
        con.iniciar()
        responder_folha(con, convidado=True)
        assert esperar(lambda: feitos), erros
        assert feitos[0][0] == 'smb://nas/Publico'
        assert sv.Config().mapeados() == [{'url': 'smb://nas/Publico', 'convidado': True}]
        # senha errada: a folha volta com o aviso; depois o usuário cancela
        con = sv.Conexao('sftp://srv', GvfsFalso(convidado_ok=False), sv.Config())
        con.falhou.connect(erros.append)
        con.iniciar()
        responder_folha(con, senha='errada')
        assert esperar(lambda: isinstance(con.dialogo, sv.FolhaAutenticacao) and con.dialogo.isVisible()
                       and not con.dialogo.convidado.isEnabled())
        assert esperar(lambda: con.dialogo.findChildren(sv.QLabel) and any(
            'incorretos' in l.text() for l in con.dialogo.findChildren(sv.QLabel))), 'sem aviso de senha errada'
        con.dialogo.reject()
        assert esperar(lambda: erros == ['']), f'cancelar deve terminar sem mensagem: {erros}'

    @caso
    def dialogo_favoritos_recentes_e_endereco_invalido():
        limpar()
        abertos = []
        cfg = sv.Config()
        cfg.lembrar('sftp://srv')
        d = sv.DialogoConectar(cfg, GvfsFalso(exige_senha=False), abrir=abertos.append)
        d.show()
        assert d.endereco.text() == 'sftp://srv', 'não sugeriu o último recente'
        d.endereco.setText('nas/Dados')
        d.b_mais.click()
        assert d.lista.count() == 1 and d.lista.item(0).text() == 'smb://nas/Dados'
        assert sv.Config().favoritos() == ['smb://nas/Dados']
        d.endereco.setText('gopher://x')
        d.ok.click()
        assert d.aviso.isVisible() and 'não é aceito' in d.aviso.text()
        d.b_recentes.click()
        textos = [a.text() for a in d.menu.actions()]
        assert 'sftp://srv' in textos and 'Limpar Servidores Recentes' in textos, textos
        d.menu.close()
        d.lista.setCurrentRow(0)
        assert d.endereco.text() == 'smb://nas/Dados'
        d.b_menos.click()
        assert d.lista.count() == 0 and sv.Config().favoritos() == []
        d.endereco.setText('smb://nas/Dados')
        d.ok.click()
        assert esperar(lambda: abertos), 'não abriu a pasta no Arquivos'
        assert abertos[0] == str(GVFS / 'smb-share:server=nas,share=Dados')
        assert d.result() == QDialog.Accepted
        assert os.path.islink(LINKS / 'Dados em nas') and not sv.Config().mapeados()

    @caso
    def dialogo_mostra_erro_do_servidor():
        limpar()
        d = sv.DialogoConectar(sv.Config(), GvfsFalso(convidado_ok=False), abrir=lambda c: None)
        d.show()
        d.endereco.setText('sftp://srv')
        d.ok.click()
        for _ in range(3):
            assert esperar(lambda: isinstance(d.conexao and d.conexao.dialogo, sv.FolhaAutenticacao)
                           and d.conexao.dialogo.isVisible())
            responder_folha(d.conexao, senha='errada')
            esperar(lambda: False, 0.05)
        assert esperar(lambda: 'Permissão negada' in d.aviso.text()), d.aviso.text()
        assert 'Não foi possível conectar ao servidor “srv”' in d.aviso.text() and d.ok.isEnabled()
        assert d.isVisible(), 'fechou com erro'

    # ------------------------------------------------------------ reconexão
    @caso
    def reconectar_monta_so_o_que_falta_em_silencio():
        limpar()
        cfg = sv.Config()
        for u in ('smb://ana@nas/Dados', 'smb://nas/Publico', 'smb://bia@nas/Sem%20senha', 'sftp://ana@srv'):
            cfg.mapear(u, convidado='@' not in u)
        g = GvfsFalso(salvas={'smb://ana@nas/Dados'})
        os.makedirs(g.pasta('sftp://ana@srv'))          # já montado
        avisos, fim = [], []
        sv.reconectar(cfg, g, lambda f, x: fim.append((f, x)), lambda t, m: avisos.append((t, m)))
        assert esperar(lambda: fim), 'não terminou'
        feitos, falhas = fim[0]
        assert feitos == ['smb://ana@nas/Dados', 'smb://nas/Publico'], feitos
        assert falhas == ['smb://bia@nas/Sem%20senha'], falhas
        assert 'sftp://ana@srv' not in g.montagens, 'remontou o que já estava montado'
        assert all(r[0] == 'cancelado' or r[4] for r in g.respostas), 'perguntou senha no início da sessão'
        assert len(avisos) == 1 and 'Sem senha em nas' in avisos[0][1], avisos
        for n in ('Dados em nas', 'Publico em nas', 'srv'):
            assert os.path.islink(LINKS / n), f'faltou o atalho {n}'

    @caso
    def versao_e_agente_sem_mapeados_sai_logo():
        import subprocess
        r = subprocess.run([sys.executable, str(SRV), '--version'], capture_output=True, text=True, timeout=30)
        assert r.stdout.strip() == f'macbook-servidores {sv.__version__}', r.stdout
        limpar()
        t = time.time()
        r = subprocess.run([sys.executable, str(SRV), '--reconectar'], capture_output=True, text=True, timeout=30)
        assert r.returncode == 0 and time.time() - t < 10, (r.returncode, r.stderr[-300:])

    so = os.environ.get('SO', '')
    sel = [c for c in casos if so in c.__name__]
    ok = 0
    for c in sel:
        try:
            c()
            ok += 1
            print(f'OK    servidores: {c.__name__.replace("_", " ")}')
        except Exception as e:
            print(f'FALHA servidores: {c.__name__.replace("_", " ")}\n        → {e}')
            if os.environ.get('DEPURAR'):
                traceback.print_exc()
        for w in QApplication.topLevelWidgets():
            w.close()
    print(f'== Servidores: {ok}/{len(sel)} OK')
    shutil.rmtree(BASE, ignore_errors=True)
    return 0 if ok == len(sel) else 1


if __name__ == '__main__':
    sys.exit(main())
