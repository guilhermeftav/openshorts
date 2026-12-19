# -*- coding: utf-8 -*-
"""OpenShorts em Português — aplicativo de desktop (Windows, Mac e Linux).

Programa com janela própria e visual moderno (tema escuro, igual ao da
interface web), SEM navegador e SEM link do YouTube: você envia apenas
arquivos de vídeo do seu computador.

O que ele faz sozinho ao abrir:
  1. Verifica se o servidor OpenShorts (Docker, porta 8000) está rodando
  2. Se não estiver, oferece o botão "Iniciar servidor" (roda o Docker
     automaticamente na pasta do repositório, se ela for encontrada)
  3. Você escolhe o vídeo, ajusta as opções e clica em "Gerar Shorts"

Uso sem empacotar (para testar):
    pip install customtkinter
    python openshorts_desktop.py

Para virar um executável (.exe no Windows):
    duplo clique em build-windows.bat (gera dist/OpenShortsPT.exe)
"""
import json
import mimetypes
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import uuid
from tkinter import filedialog, messagebox

try:
    import customtkinter as ctk
except ImportError:
    messagebox.showerror(
        "OpenShorts em Português",
        "Falta a biblioteca de visual (customtkinter).\n\n"
        "Instale com:\n    pip install customtkinter\n\n"
        "Ou gere o executável com build-windows.bat, que instala tudo sozinho.")
    sys.exit(1)

# ---------------------------------------------------------------------------
# Cliente da API do OpenShorts (embutido neste arquivo de propósito: o
# programa é um arquivo único, então o executável nunca fica sem esta parte).
# Contrato (app.py): GET /health, GET /api/config, POST /api/process,
# GET /api/status/{id}, GET /api/jobs/{id}/download-all, POST /api/social/post
# ---------------------------------------------------------------------------
class ErroOpenShorts(Exception):
    """Erro legível exibido para o usuário."""


def _ler_resposta(resp):
    corpo = resp.read()
    try:
        return json.loads(corpo.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return {}


def _mensagem_erro(corpo_bytes, status):
    try:
        dados = json.loads(corpo_bytes.decode("utf-8") or "{}")
        detalhe = dados.get("detail")
        if isinstance(detalhe, str) and detalhe:
            return detalhe
        if isinstance(detalhe, dict) and detalhe.get("message"):
            return detalhe["message"]
    except (ValueError, UnicodeDecodeError):
        pass
    return "Erro HTTP %s do servidor." % status


def _multipart(campos):
    """Monta um corpo multipart/form-data. campos: {nome: valor | ('__arquivo__', caminho)}."""
    limite = "----OpenShortsPT" + uuid.uuid4().hex
    partes = []
    for nome, valor in campos.items():
        if isinstance(valor, tuple) and valor and valor[0] == "__arquivo__":
            caminho = valor[1]
            tipo = mimetypes.guess_type(caminho)[0] or "application/octet-stream"
            with open(caminho, "rb") as f:
                conteudo = f.read()
            partes.append(
                ("--%s\r\n"
                 'Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
                 "Content-Type: %s\r\n\r\n" % (limite, nome, os.path.basename(caminho), tipo))
                .encode("utf-8") + conteudo + b"\r\n")
        else:
            if isinstance(valor, (list, tuple)):
                valor = ",".join(str(v) for v in valor)
            partes.append(
                ("--%s\r\n"
                 'Content-Disposition: form-data; name="%s"\r\n\r\n%s\r\n'
                 % (limite, nome, valor)).encode("utf-8"))
    partes.append(("--%s--\r\n" % limite).encode("utf-8"))
    return b"".join(partes), "multipart/form-data; boundary=%s" % limite


class ClienteOpenShorts:
    # Endereço padrão: o backend do Docker publica a porta 8000
    PADRAO_API = "http://localhost:8000"

    def __init__(self, api_base="", chave_gemini="", chave_upload_post="", timeout=120):
        self.api_base = (api_base or "").strip() or self.PADRAO_API
        self.api_base = self.api_base.rstrip("/")
        self.chave_gemini = (chave_gemini or "").strip()
        self.chave_upload_post = (chave_upload_post or "").strip()
        self.timeout = timeout

    def _url(self, caminho):
        return self.api_base + caminho

    def _cabecalhos(self, extra=None):
        cab = dict(extra or {})
        if self.chave_gemini:
            cab["X-Gemini-Key"] = self.chave_gemini
        return cab

    def _pedir(self, caminho, metodo="GET", corpo=None, cabecalhos=None):
        req = urllib.request.Request(
            self._url(caminho), data=corpo, method=metodo,
            headers=self._cabecalhos(cabecalhos))
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, _ler_resposta(resp)
        except urllib.error.HTTPError as e:
            raise ErroOpenShorts(_mensagem_erro(e.read(), e.code))
        except urllib.error.URLError as e:
            raise ErroOpenShorts(
                "Não consegui falar com o servidor (%s). "
                "Suba o backend com \"docker compose up\" ou ative o modo demonstração."
                % (e.reason,))

    def _baixar_bytes(self, caminho_ou_url):
        url = caminho_ou_url if caminho_ou_url.startswith("http") else self._url(caminho_ou_url)
        req = urllib.request.Request(url, headers=self._cabecalhos())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            raise ErroOpenShorts(_mensagem_erro(e.read(), e.code))
        except urllib.error.URLError as e:
            raise ErroOpenShorts("Não consegui baixar o arquivo (%s)." % (e.reason,))

    def testar_conexao(self):
        try:
            self._pedir("/health")
            _, cfg = self._pedir("/api/config")
            extra = ""
            if cfg.get("localLlm"):
                extra = " (LLM local detectado — chave do Gemini opcional)"
            return True, "Servidor conectado!" + extra
        except ErroOpenShorts as e:
            return False, str(e)
        except Exception as e:  # nunca derruba a thread que chama
            return False, "Não consegui falar com o servidor: %s" % e

    def processar_arquivo(self, caminho_arquivo, opcoes):
        campos = dict(opcoes)
        campos["file"] = ("__arquivo__", caminho_arquivo)
        corpo, tipo = _multipart(campos)
        _, dados = self._pedir("/api/process", metodo="POST", corpo=corpo,
                               cabecalhos={"Content-Type": tipo})
        job_id = dados.get("job_id") or dados.get("jobId")
        if not job_id:
            raise ErroOpenShorts("O servidor não devolveu o ID do trabalho. Resposta: %s" % dados)
        return job_id

    def status(self, job_id):
        _, dados = self._pedir("/api/status/" + job_id)
        return dados

    def baixar_zip(self, job_id, destino):
        dados = self._baixar_bytes("/api/jobs/%s/download-all" % job_id)
        with open(destino, "wb") as f:
            f.write(dados)
        return destino

    def baixar_clipe(self, clipe, destino):
        caminho = clipe.get("download_url") or clipe.get("video_url") or ""
        if not caminho:
            raise ErroOpenShorts("Este clipe não tem arquivo para baixar.")
        dados = self._baixar_bytes(caminho)
        with open(destino, "wb") as f:
            f.write(dados)
        return destino

    def publicar(self, job_id, indice_clipe, plataformas, titulo, descricao):
        if not self.chave_upload_post:
            raise ErroOpenShorts("Informe sua chave do Upload-Post na aba Configuração para publicar.")
        corpo = json.dumps({
            "job_id": job_id, "clip_index": indice_clipe,
            "platforms": list(plataformas),
            "title": titulo or "", "description": descricao or "",
        }).encode("utf-8")
        _, dados = self._pedir("/api/social/post", metodo="POST", corpo=corpo,
                               cabecalhos={"Content-Type": "application/json",
                                           "X-Upload-Post-Key": self.chave_upload_post})
        return dados

TITULO = "OpenShorts em Português"
ARQUIVO_CONFIG = os.path.join(os.path.expanduser("~"), ".openshorts_pt.json")

# Paleta igual à da interface web (interface-pt/style.css)
FUNDO = "#0f1115"
CARTAO = "#171a21"
CARTAO2 = "#1d212b"
TEXTO = "#eef1f6"
TEXTO_SUAVE = "#a7b0c2"
DESTAQUE = "#ff4d6d"
DESTAQUE_HOVER = "#c9184a"
OK = "#2ecc71"
ERRO = "#ff5c5c"
AVISO = "#f1c40f"

PLATAFORMAS = [("tiktok", "TikTok"), ("instagram", "Instagram"), ("youtube", "YouTube"),
               ("facebook", "Facebook"), ("linkedin", "LinkedIn"),
               ("threads", "Threads"), ("bluesky", "Bluesky")]

PASSOS_DEMO = [
    "📥 Preparando o vídeo de demonstração…",
    "🎧 Transcrevendo o áudio…",
    "🧠 A IA (Gemini) está analisando os melhores momentos…",
    "✂️ Cortando os trechos virais…",
    "🎨 Reenquadrando para vertical 9:16…",
    "💬 Gerando legendas automáticas…",
    "🎯 Adicionando o texto de gancho…",
    "✅ Pronto!",
]

GUIA_TEXTO = """COMO USAR O OPENSHORTS EM PORTUGUÊS (programa de desktop)

Este programa usa apenas ARQUIVOS de vídeo do seu computador (sem YouTube).

Ao abrir, ele verifica o servidor automaticamente:
- Se o servidor estiver rodando: status verde "Servidor conectado".
- Se não estiver: clique em "Iniciar servidor" — o programa sobe o Docker
  sozinho na pasta do repositório (se não achar, ele pede para você escolher
  a pasta uma vez).

Passo a passo
1. Configuração: cole a chave grátis do Gemini (aistudio.google.com/app/apikey)
   e clique em "Testar conexão". (Opcional) Cole a chave do Upload-Post para
   publicar nas redes sociais.
2. Vídeo: clique em "Escolher vídeo" e selecione um arquivo do seu computador
   (mínimo de 45 segundos). Marque a confirmação de direitos.
3. Opções: deixe o padrão (vertical 9:16, 5 clipes, 15-60 s, legendas e
   gancho ligados) ou ajuste como quiser.
4. Processar: clique em "Gerar Shorts agora" e acompanhe o registro.
5. Resultados: abra, baixe ou copie título/descrição de cada clipe.
6. Publicar (opcional): envie direto para TikTok, Instagram, YouTube...

Problemas comuns
- "Servidor não encontrado": clique em "Iniciar servidor" na tela inicial.
  Se o Docker não estiver aberto, abra o Docker Desktop primeiro.
- "Chave inválida": cole a chave do Gemini na aba Configuração.
- "Vídeo muito curto": o vídeo precisa de pelo menos 45 segundos.
- Sem servidor para testar? Marque "Modo demonstração" na aba Configuração.
"""


def _demo_video_path():
    candidatos = []
    if getattr(sys, "frozen", False):
        candidatos.append(os.path.join(sys._MEIPASS, "demo-openshorts.mp4"))
        candidatos.append(os.path.join(os.path.dirname(sys.executable), "demo-openshorts.mp4"))
    base = os.path.dirname(os.path.abspath(__file__))
    candidatos += [os.path.join(base, "demo-openshorts.mp4"),
                   os.path.join(base, "..", "demo-openshorts.mp4"),
                   os.path.join(os.getcwd(), "demo-openshorts.mp4")]
    for c in candidatos:
        if os.path.isfile(c):
            return c
    return None


def _achar_repositorio():
    """Procura a pasta do repositório (onde está o docker-compose.yml)."""
    candidatos = []
    if getattr(sys, "frozen", False):
        candidatos.append(os.path.dirname(sys.executable))
    base = os.path.dirname(os.path.abspath(__file__))
    candidatos += [base, os.path.join(base, ".."), os.getcwd(),
                   os.path.join(os.path.expanduser("~"), "openshorts")]
    for c in candidatos:
        if os.path.isfile(os.path.join(c, "docker-compose.yml")):
            return os.path.abspath(c)
    return None


class App:
    def __init__(self, raiz):
        self.raiz = raiz
        self.raiz.title(TITULO)
        self.raiz.geometry("1120x760")
        self.raiz.minsize(980, 680)
        self.fila = queue.Queue()
        self.job_id = None
        self.clipes = []
        self.arquivo = None
        self.parar_poll = False

        self._carregar_config()
        self._montar_janela()
        self.raiz.after(120, self._processar_fila)
        self.raiz.protocol("WM_DELETE_WINDOW", self._ao_fechar)
        # Ao abrir: verifica o servidor sozinho (sem travar a janela).
        self.raiz.after(500, self._testar_conexao)

    # ------------------------------------------------------------------ config
    def _carregar_config(self):
        self.cfg = {"api_base": "", "chave_gemini": "", "chave_upload_post": "",
                    "demo": False, "pasta_repo": ""}
        try:
            with open(ARQUIVO_CONFIG, encoding="utf-8") as f:
                self.cfg.update(json.load(f))
        except (OSError, ValueError):
            pass

    def _salvar_config(self):
        self.cfg = {
            "api_base": self.api_base.get().strip(),
            "chave_gemini": self.chave_gemini.get().strip(),
            "chave_upload_post": self.chave_upload_post.get().strip(),
            "demo": self.demo_var.get(),
            "pasta_repo": self.cfg.get("pasta_repo", ""),
        }
        try:
            with open(ARQUIVO_CONFIG, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def _cliente(self):
        return ClienteOpenShorts(self.api_base.get().strip(),
                                 self.chave_gemini.get().strip(),
                                 self.chave_upload_post.get().strip())

    def _demo_ativo(self):
        return self.demo_var.get()

    # ------------------------------------------------------------------ janela
    def _montar_janela(self):
        self.raiz.configure(fg_color=FUNDO)

        # Barra superior
        topo = ctk.CTkFrame(self.raiz, fg_color=FUNDO, height=64)
        topo.pack(fill="x", padx=16, pady=(12, 4))
        ctk.CTkLabel(topo, text="✂️  OpenShorts em Português",
                     font=ctk.CTkFont(size=22, weight="bold"), text_color=TEXTO).pack(side="left")
        self.status_servidor = ctk.CTkLabel(topo, text="● verificando servidor…",
                                            font=ctk.CTkFont(size=13),
                                            text_color=TEXTO_SUAVE, fg_color=CARTAO,
                                            corner_radius=16, padx=14, pady=6)
        self.status_servidor.pack(side="right")
        ctk.CTkButton(topo, text="?  Como usar", width=110, fg_color=CARTAO2,
                      hover_color=CARTAO, command=self._abrir_ajuda).pack(side="right", padx=(0, 10))

        # Banner do servidor (aparece quando o backend está fora do ar)
        self.banner = ctk.CTkFrame(self.raiz, fg_color="#3a2a12", corner_radius=12)
        self.banner.pack(fill="x", padx=16, pady=(6, 0))
        ctk.CTkLabel(self.banner, text="⚠️ Servidor OpenShorts não encontrado. "
                                       "Clique em “Iniciar servidor” para o programa subir tudo sozinho.",
                     text_color=AVISO, font=ctk.CTkFont(size=13)).pack(side="left", padx=14, pady=10)
        ctk.CTkButton(self.banner, text="▶  Iniciar servidor", fg_color=DESTAQUE,
                      hover_color=DESTAQUE_HOVER, command=self._iniciar_servidor).pack(side="right", padx=10, pady=8)

        corpo = ctk.CTkFrame(self.raiz, fg_color=FUNDO)
        corpo.pack(fill="both", expand=True, padx=16, pady=(10, 8))

        # Menu lateral com os passos
        lateral = ctk.CTkFrame(corpo, fg_color=CARTAO, width=210, corner_radius=14)
        lateral.pack(side="left", fill="y", padx=(0, 12))
        lateral.pack_propagate(False)
        self.botoes_passos = {}
        passos = [("config", "1 · Configuração"), ("video", "2 · Vídeo"),
                  ("opcoes", "3 · Opções"), ("processar", "4 · Processar"),
                  ("resultados", "5 · Resultados"), ("publicar", "6 · Publicar")]
        for chave, rotulo in passos:
            btn = ctk.CTkButton(lateral, text=rotulo, anchor="w", fg_color="transparent",
                                hover_color=CARTAO2, text_color=TEXTO_SUAVE,
                                font=ctk.CTkFont(size=14), height=44,
                                command=lambda c=chave: self._mostrar_passo(c))
            btn.pack(fill="x", padx=10, pady=4)
            self.botoes_passos[chave] = btn
        ctk.CTkLabel(lateral, text="Vídeos longos →\nShorts virais 9:16",
                     text_color=TEXTO_SUAVE, font=ctk.CTkFont(size=12)).pack(side="bottom", padx=12, pady=14)

        # Área principal (um cartão por passo)
        self.paineis = {}
        for chave in ("config", "video", "opcoes", "processar", "resultados", "publicar"):
            painel = ctk.CTkFrame(corpo, fg_color=CARTAO, corner_radius=14)
            painel.pack(side="left", fill="both", expand=True)
            self.paineis[chave] = painel
        self._painel_config()
        self._painel_video()
        self._painel_opcoes()
        self._painel_processar()
        self._painel_resultados()
        self._painel_publicar()
        self._mostrar_passo("config")

    def _mostrar_passo(self, chave):
        for k, painel in self.paineis.items():
            if k == chave:
                painel.pack(side="left", fill="both", expand=True)
            else:
                painel.pack_forget()
        for k, btn in self.botoes_passos.items():
            btn.configure(fg_color=DESTAQUE if k == chave else "transparent",
                          text_color="#ffffff" if k == chave else TEXTO_SUAVE)

    @staticmethod
    def _titulo(painel, texto, subtitulo):
        ctk.CTkLabel(painel, text=texto, font=ctk.CTkFont(size=20, weight="bold"),
                     text_color=TEXTO).pack(anchor="w", padx=20, pady=(18, 2))
        ctk.CTkLabel(painel, text=subtitulo, text_color=TEXTO_SUAVE,
                     font=ctk.CTkFont(size=13), wraplength=820, justify="left").pack(anchor="w", padx=20, pady=(0, 14))

    @staticmethod
    def _rotulo(painel, texto):
        ctk.CTkLabel(painel, text=texto, text_color=TEXTO,
                     font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=20, pady=(10, 4))

    # ---- passo 1: configuração -------------------------------------------------
    def _painel_config(self):
        p = self.paineis["config"]
        self._titulo(p, "Configuração",
                     "Conecte ao servidor e informe suas chaves. Só precisa fazer isso uma vez — "
                     "elas ficam salvas no seu computador.")
        self._rotulo(p, "Endereço do servidor (API)")
        self.api_base = ctk.CTkEntry(p, placeholder_text="http://localhost:8000 (deixe vazio para o padrão)")
        self.api_base.insert(0, self.cfg["api_base"])
        self.api_base.pack(fill="x", padx=20)

        self._rotulo(p, "Chave da API do Google Gemini *")
        self.chave_gemini = ctk.CTkEntry(p, placeholder_text="Cole aqui sua chave do Gemini", show="•")
        self.chave_gemini.insert(0, self.cfg["chave_gemini"])
        self.chave_gemini.pack(fill="x", padx=20)
        ctk.CTkLabel(p, text="Grátis em aistudio.google.com/app/apikey",
                     text_color=TEXTO_SUAVE, font=ctk.CTkFont(size=12)).pack(anchor="w", padx=20)

        self._rotulo(p, "Chave do Upload-Post (opcional — para publicar nas redes)")
        self.chave_upload_post = ctk.CTkEntry(p, placeholder_text="Cole aqui sua chave do Upload-Post", show="•")
        self.chave_upload_post.insert(0, self.cfg["chave_upload_post"])
        self.chave_upload_post.pack(fill="x", padx=20)
        ctk.CTkLabel(p, text="Grátis em upload-post.com (10 publicações/mês).",
                     text_color=TEXTO_SUAVE, font=ctk.CTkFont(size=12)).pack(anchor="w", padx=20)

        linha = ctk.CTkFrame(p, fg_color="transparent")
        linha.pack(fill="x", padx=20, pady=(16, 0))
        ctk.CTkButton(linha, text="Testar conexão", fg_color=DESTAQUE,
                      hover_color=DESTAQUE_HOVER, command=self._testar_conexao).pack(side="left")
        ctk.CTkButton(linha, text="▶  Iniciar servidor", fg_color=CARTAO2,
                      hover_color=CARTAO, command=self._iniciar_servidor).pack(side="left", padx=(10, 0))
        self.feedback_config = ctk.CTkLabel(linha, text="", text_color=TEXTO_SUAVE)
        self.feedback_config.pack(side="left", padx=(12, 0))

        self.demo_var = tk.BooleanVar(value=self.cfg["demo"])
        ctk.CTkCheckBox(p, text="🧪 Modo demonstração (testar sem servidor)",
                        variable=self.demo_var, command=self._ao_mudar_demo).pack(anchor="w", padx=20, pady=(18, 0))
        ctk.CTkLabel(p, text="Simula o processamento com o vídeo de demonstração do repositório.",
                     text_color=TEXTO_SUAVE, font=ctk.CTkFont(size=12)).pack(anchor="w", padx=20)

        for var in (self.api_base, self.chave_gemini, self.chave_upload_post):
            var.bind("<FocusOut>", lambda _e: self._salvar_config())

    def _ao_mudar_demo(self):
        self._salvar_config()
        if self._demo_ativo():
            self._definir_status("modo demonstração", AVISO)
            self.banner.pack_forget()
            self.feedback_config.configure(text="Modo demonstração ativo.")
        else:
            self._testar_conexao()

    def _definir_status(self, texto, cor):
        self.status_servidor.configure(text="● " + texto, text_color=cor)

    def _testar_conexao(self):
        if self._demo_ativo():
            self._ao_mudar_demo()
            return
        self._salvar_config()
        self.feedback_config.configure(text="Testando…")
        cliente = self._cliente()

        def trabalho():
            ok, msg = cliente.testar_conexao()
            self.fila.put(("conexao", ok, msg))
        threading.Thread(target=trabalho, daemon=True).start()

    def _iniciar_servidor(self):
        """Sobe o backend com Docker automaticamente (se a pasta for encontrada)."""
        self._salvar_config()
        pasta = self.cfg.get("pasta_repo") or _achar_repositorio()
        if not pasta or not os.path.isfile(os.path.join(pasta, "docker-compose.yml")):
            pasta = filedialog.askdirectory(title="Escolha a pasta do repositório OpenShorts "
                                                  "(onde está o docker-compose.yml)")
            if not pasta:
                return
            self.cfg["pasta_repo"] = pasta
            self._salvar_config()
        self.feedback_config.configure(text="Iniciando o servidor com Docker… (pode levar 1–2 min na primeira vez)")
        self._definir_status("iniciando servidor…", AVISO)

        def trabalho():
            # 1) O Docker Desktop está aberto e respondendo?
            try:
                info = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=30)
                if info.returncode != 0:
                    self.fila.put(("servidor_erro",
                                   "O Docker Desktop não está rodando.\n\n"
                                   "Abra o Docker Desktop, aguarde o ícone da baleia ficar "
                                   "estável (\"Docker Desktop is running\") e clique em "
                                   "\"Iniciar servidor\" de novo."))
                    return
            except FileNotFoundError:
                self.fila.put(("servidor_erro", "O Docker não foi encontrado. Instale o Docker Desktop "
                                                "(docker.com) e tente de novo."))
                return
            except Exception as e:
                self.fila.put(("servidor_erro", "Não consegui falar com o Docker: %s" % e))
                return
            # 2) Sobe os containers (a primeira vez baixa e compila tudo: demora)
            try:
                proc = subprocess.Popen(["docker", "compose", "up", "-d", "--build"],
                                        cwd=pasta, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True)
                saida, _ = proc.communicate(timeout=1800)
                if proc.returncode != 0:
                    dica = ("\n\nDica: rode \"docker compose up --build\" no terminal, na pasta "
                           "do repositório, para ver o erro completo. Se o erro for "
                           "\"failed to execute bake\", feche o Docker Desktop, rode "
                           "\"wsl --shutdown\" no PowerShell, reabra o Docker Desktop "
                           "e tente de novo. Verifique também se há pelo menos 20 GB "
                           "livres no disco C:.")
                    self.fila.put(("servidor_erro", "O Docker retornou erro:\n" + (saida or "")[-2000:] + dica))
                    return
            except FileNotFoundError:
                self.fila.put(("servidor_erro", "O Docker não foi encontrado. Abra o Docker Desktop e tente de novo."))
                return
            except Exception as e:  # timeout ou outro erro
                self.fila.put(("servidor_erro", "Não consegui iniciar o servidor: %s" % e))
                return
            # Aguarda o backend responder (a primeira vez pode demorar alguns minutos)
            try:
                cliente = ClienteOpenShorts(self.api_base.get(), self.chave_gemini.get(),
                                           self.chave_upload_post.get(), timeout=8)
            except Exception:
                cliente = self._cliente()
            tempo_inicial = time.time()
            ultimo_reporte = -60
            while True:
                try:
                    ok, _msg = cliente.testar_conexao()
                except Exception:
                    ok = False
                if ok:
                    self.fila.put(("conexao", True, "Servidor iniciado e conectado! 🎉"))
                    return
                decorrido = int(time.time() - tempo_inicial)
                if decorrido >= 300:  # 5 minutos
                    break
                if decorrido - ultimo_reporte >= 30:
                    ultimo_reporte = decorrido
                    self.fila.put(("servidor_espera",
                                   "Servidor iniciado — aguardando ele ficar pronto… "
                                   "(%ds de até 300s)" % decorrido))
                time.sleep(2)
            self.fila.put(("servidor_erro",
                           "O Docker subiu, mas o servidor ainda não respondeu após 5 minutos.\n\n"
                           "As imagens podem estar baixando ainda. Espere mais uns minutos e "
                           "clique em \"Testar conexão\". Se persistir, abra o Docker Desktop "
                           "e veja a aba \"Logs\" do container \"backend\"."))
        threading.Thread(target=trabalho, daemon=True).start()

    # ---- passo 2: vídeo (somente upload) -----------------------------------------
    def _painel_video(self):
        p = self.paineis["video"]
        self._titulo(p, "Escolha o vídeo",
                     "Selecione um arquivo de vídeo do seu computador. "
                     "O vídeo precisa ter pelo menos 45 segundos.")
        self._rotulo(p, "Arquivo de vídeo")
        linha = ctk.CTkFrame(p, fg_color="transparent")
        linha.pack(fill="x", padx=20)
        ctk.CTkButton(linha, text="📁  Escolher vídeo…", fg_color=DESTAQUE,
                      hover_color=DESTAQUE_HOVER, height=42, command=self._escolher_arquivo).pack(side="left")
        ctk.CTkButton(linha, text="Usar vídeo de demonstração", fg_color=CARTAO2,
                      hover_color=CARTAO, command=self._usar_demo).pack(side="left", padx=(10, 0))
        self.arquivo_label = ctk.CTkLabel(p, text="Nenhum arquivo escolhido ainda.",
                                          text_color=TEXTO_SUAVE, wraplength=820, justify="left")
        self.arquivo_label.pack(anchor="w", padx=20, pady=(12, 0))

        self.confirmar_var = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(p, text="Confirmo que tenho os direitos ou autorização para processar este conteúdo. *",
                        variable=self.confirmar_var).pack(anchor="w", padx=20, pady=(22, 0))

    def _escolher_arquivo(self):
        caminho = filedialog.askopenfilename(
            title="Escolha o vídeo",
            filetypes=[("Vídeos", "*.mp4 *.mov *.mkv *.webm *.avi"), ("Todos os arquivos", "*.*")])
        if caminho:
            self._definir_arquivo(caminho)

    def _usar_demo(self):
        caminho = _demo_video_path()
        if caminho:
            self._definir_arquivo(caminho)
        else:
            messagebox.showinfo(TITULO, "Vídeo de demonstração não encontrado ao lado do programa.")

    def _definir_arquivo(self, caminho):
        self.arquivo = caminho
        mb = os.path.getsize(caminho) / 1024 / 1024
        self.arquivo_label.configure(
            text="✅ %s  (%.1f MB)" % (os.path.basename(caminho), mb), text_color=OK)

    # ---- passo 3: opções ---------------------------------------------------------
    def _painel_opcoes(self):
        p = self.paineis["opcoes"]
        self._titulo(p, "Opções dos Shorts",
                     "Ajuste como você quer os clipes. Se não souber o que escolher, deixe tudo como está.")

        grade = ctk.CTkFrame(p, fg_color="transparent")
        grade.pack(fill="x", padx=20)
        ctk.CTkLabel(grade, text="Formato", text_color=TEXTO).grid(row=0, column=0, sticky="w", pady=6)
        self.formato = ctk.CTkComboBox(grade, values=["vertical", "square", "horizontal", "auto"], width=220)
        self.formato.set("vertical")
        self.formato.grid(row=0, column=1, sticky="w", padx=(12, 0), pady=6)
        ctk.CTkLabel(grade, text="(vertical 9:16 = Shorts, TikTok e Reels)",
                     text_color=TEXTO_SUAVE).grid(row=0, column=2, sticky="w", padx=(10, 0))

        ctk.CTkLabel(grade, text="Quantos clipes? (1–15)", text_color=TEXTO).grid(row=1, column=0, sticky="w", pady=6)
        self.num_clipes = ctk.CTkEntry(grade, width=80)
        self.num_clipes.insert(0, "5")
        self.num_clipes.grid(row=1, column=1, sticky="w", padx=(12, 0), pady=6)

        ctk.CTkLabel(grade, text="Duração mínima (s)", text_color=TEXTO).grid(row=2, column=0, sticky="w", pady=6)
        self.dur_min = ctk.CTkEntry(grade, width=80)
        self.dur_min.insert(0, "15")
        self.dur_min.grid(row=2, column=1, sticky="w", padx=(12, 0), pady=6)

        ctk.CTkLabel(grade, text="Duração máxima (s)", text_color=TEXTO).grid(row=3, column=0, sticky="w", pady=6)
        self.dur_max = ctk.CTkEntry(grade, width=80)
        self.dur_max.insert(0, "60")
        self.dur_max.grid(row=3, column=1, sticky="w", padx=(12, 0), pady=6)

        self.legendas_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(p, text="Legendas automáticas (texto na tela sincronizado com a fala)",
                        variable=self.legendas_var).pack(anchor="w", padx=20, pady=(14, 0))
        self.hook_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(p, text="Texto de gancho (frase de impacto no começo do clipe)",
                        variable=self.hook_var).pack(anchor="w", padx=20, pady=(6, 0))

        ctk.CTkLabel(p, text="Layouts especiais (opcional — vídeos com 2 pessoas ou tela compartilhada):",
                     text_color=TEXTO_SUAVE).pack(anchor="w", padx=20, pady=(18, 4))
        self.layouts_vars = {}
        for valor, rotulo in [("split", "Duas pessoas empilhadas"), ("screencast", "Tela compartilhada"),
                              ("speaker_cut", "Cortes por falante"), ("punch_in", "Zoom nos momentos-chave")]:
            var = tk.BooleanVar(value=False)
            self.layouts_vars[valor] = var
            ctk.CTkCheckBox(p, text=rotulo, variable=var).pack(anchor="w", padx=20, pady=2)

    def _opcoes(self):
        return {
            "acknowledged": True,
            "output_format": self.formato.get(),
            "target_clipes": int(self.num_clipes.get()),
            "clip_min_seconds": int(self.dur_min.get()),
            "clip_max_seconds": int(self.dur_max.get()),
            "captions": "true" if self.legendas_var.get() else "false",
            "auto_hook": "true" if self.hook_var.get() else "false",
            "layouts": [k for k, v in self.layouts_vars.items() if v.get()],
        }

    def _validar(self):
        if not self.arquivo:
            return "Escolha um arquivo de vídeo na aba Vídeo."
        if not self.confirmar_var.get():
            return "Marque a confirmação de direitos na aba Vídeo."
        try:
            n, mn, mx = int(self.num_clipes.get()), int(self.dur_min.get()), int(self.dur_max.get())
        except ValueError:
            return "Informe números inteiros nas opções."
        if not (1 <= n <= 15):
            return "Número de clipes: informe entre 1 e 15."
        if not (5 <= mn <= 175 and 10 <= mx <= 180):
            return "Durações: mínima entre 5 e 175 s, máxima entre 10 e 180 s."
        if mx < mn + 5:
            return "A duração máxima precisa ser pelo menos 5 s maior que a mínima."
        return None

    # ---- passo 4: processar ---------------------------------------------------------
    def _painel_processar(self):
        p = self.paineis["processar"]
        self._titulo(p, "Gerar os Shorts",
                     "Envie o vídeo e acompanhe o processamento ao vivo. "
                     "Sem placa de vídeo, um vídeo de 8 minutos leva de 5 a 8 minutos.")
        linha = ctk.CTkFrame(p, fg_color="transparent")
        linha.pack(fill="x", padx=20)
        self.btn_gerar = ctk.CTkButton(linha, text="✂️  Gerar Shorts agora", fg_color=DESTAQUE,
                                       hover_color=DESTAQUE_HOVER, height=46,
                                       font=ctk.CTkFont(size=15, weight="bold"), command=self._gerar)
        self.btn_gerar.pack(side="left")
        self.feedback_gerar = ctk.CTkLabel(linha, text="", text_color=TEXTO_SUAVE)
        self.feedback_gerar.pack(side="left", padx=(12, 0))

        self.barra = ctk.CTkProgressBar(p, progress_color=DESTAQUE, height=16)
        self.barra.set(0)
        self.barra.pack(fill="x", padx=20, pady=(18, 6))
        self.texto_progresso = ctk.CTkLabel(p, text="", text_color=TEXTO)
        self.texto_progresso.pack(anchor="w", padx=20)

        ctk.CTkLabel(p, text="Registro do processamento:", text_color=TEXTO_SUAVE).pack(anchor="w", padx=20, pady=(12, 4))
        self.logs = ctk.CTkTextbox(p, height=240, fg_color=CARTAO2, text_color=TEXTO_SUAVE,
                                   font=ctk.CTkFont(family="Consolas", size=12))
        self.logs.pack(fill="both", expand=True, padx=20, pady=(0, 16))
        self.logs.configure(state="disabled")

    def _log(self, texto):
        self.logs.configure(state="normal")
        self.logs.insert("end", texto + "\n")
        self.logs.see("end")
        self.logs.configure(state="disabled")

    def _gerar(self):
        erro = self._validar()
        if erro:
            messagebox.showwarning(TITULO, erro)
            return
        self._salvar_config()
        self.btn_gerar.configure(state="disabled")
        self.feedback_gerar.configure(text="")
        self.barra.set(0)
        self.logs.configure(state="normal"); self.logs.delete("1.0", "end"); self.logs.configure(state="disabled")
        self._mostrar_passo("processar")
        if self._demo_ativo():
            threading.Thread(target=self._demo_trabalho, daemon=True).start()
        else:
            threading.Thread(target=self._enviar_trabalho, daemon=True).start()

    def _enviar_trabalho(self):
        cliente = self._cliente()
        try:
            job_id = cliente.processar_arquivo(self.arquivo, self._opcoes())
            self.fila.put(("job", job_id))
        except ErroOpenShorts as e:
            self.fila.put(("erro_gerar", str(e)))

    def _poll_trabalho(self, job_id):
        cliente = self._cliente()
        while not self.parar_poll:
            try:
                dados = cliente.status(job_id)
            except ErroOpenShorts as e:
                self.fila.put(("erro_gerar", str(e)))
                return
            self.fila.put(("status", dados))
            if dados.get("status") in ("complete", "completed", "done", "failed", "error"):
                return
            time.sleep(2)

    def _demo_trabalho(self):
        for i, passo in enumerate(PASSOS_DEMO):
            if self.parar_poll:
                return
            self.fila.put(("demo_passo", i, passo))
            time.sleep(0.9)
        demo = _demo_video_path()
        clipes = [
            {"video_title_for_youtube_short": "O momento mais engraçado do vídeo 😂",
             "viral_hook_text": "Você não vai acreditar nisso! 😳",
             "video_description_for_tiktok": "Assista até o fim! #shorts #viral",
             "start": 0, "end": 15, "_demo_arquivo": demo},
            {"video_title_for_youtube_short": "A parte que todo mundo comenta 🤯",
             "viral_hook_text": "Pare de fazer isso! 🚫",
             "video_description_for_tiktok": "Comente o que achou! #shorts",
             "start": 15, "end": 30, "_demo_arquivo": demo},
            {"video_title_for_youtube_short": "O final surpreendente 🔥",
             "viral_hook_text": "Isso muda tudo! 👀",
             "video_description_for_tiktok": "Siga para mais! #shorts",
             "start": 30, "end": 45, "_demo_arquivo": demo},
        ]
        self.fila.put(("clipes", clipes))

    # ---- passo 5: resultados ---------------------------------------------------------
    def _painel_resultados(self):
        p = self.paineis["resultados"]
        self._titulo(p, "Seus Shorts",
                     "Abra cada clipe no player do seu computador, baixe ou copie título/descrição.")
        linha = ctk.CTkFrame(p, fg_color="transparent")
        linha.pack(fill="x", padx=20, pady=(0, 10))
        ctk.CTkButton(linha, text="⬇️  Baixar todos (ZIP)", fg_color=DESTAQUE,
                      hover_color=DESTAQUE_HOVER, command=self._baixar_tudo).pack(side="left")
        ctk.CTkButton(linha, text="↺  Novo vídeo", fg_color=CARTAO2,
                      hover_color=CARTAO, command=self._novo).pack(side="left", padx=(10, 0))
        self.feedback_resultados = ctk.CTkLabel(linha, text="", text_color=TEXTO_SUAVE)
        self.feedback_resultados.pack(side="left", padx=(12, 0))

        self.lista_resultados = ctk.CTkScrollableFrame(p, fg_color=CARTAO2, corner_radius=12)
        self.lista_resultados.pack(fill="both", expand=True, padx=20, pady=(0, 16))
        ctk.CTkLabel(self.lista_resultados, text="😊 Nenhum clipe ainda. Gere na aba Processar — "
                                                 "os vídeos aparecem aqui.",
                     text_color=TEXTO_SUAVE).pack(padx=20, pady=30)

    def _mostrar_clipes(self, clipes):
        self.clipes = clipes
        for widget in self.lista_resultados.winfo_children():
            widget.destroy()
        if not clipes:
            ctk.CTkLabel(self.lista_resultados, text="Nenhum clipe foi gerado.",
                         text_color=TEXTO_SUAVE).pack(padx=20, pady=30)
            return
        for i, c in enumerate(clipes):
            titulo = c.get("video_title_for_youtube_short") or c.get("title") or ("Clipe %d" % (i + 1))
            gancho = c.get("viral_hook_text") or c.get("hook_text") or ""
            trecho = ""
            if c.get("start") is not None and c.get("end") is not None:
                trecho = "⏱ %ss → %ss do vídeo original" % (c["start"], c["end"])
            cartao = ctk.CTkFrame(self.lista_resultados, fg_color=CARTAO, corner_radius=12)
            cartao.pack(fill="x", padx=10, pady=6)
            ctk.CTkLabel(cartao, text="Clipe %d — %s" % (i + 1, titulo),
                         font=ctk.CTkFont(size=14, weight="bold"), text_color=TEXTO,
                         wraplength=760, justify="left").pack(anchor="w", padx=14, pady=(10, 2))
            if gancho:
                ctk.CTkLabel(cartao, text="🎯 " + gancho, text_color=DESTAQUE,
                             font=ctk.CTkFont(size=12, weight="bold")).pack(anchor="w", padx=14)
            if trecho:
                ctk.CTkLabel(cartao, text=trecho, text_color=TEXTO_SUAVE,
                             font=ctk.CTkFont(size=12)).pack(anchor="w", padx=14)
            botoes = ctk.CTkFrame(cartao, fg_color="transparent")
            botoes.pack(anchor="w", padx=14, pady=(8, 12))
            ctk.CTkButton(botoes, text="▶️ Abrir", fg_color=DESTAQUE, hover_color=DESTAQUE_HOVER,
                          command=lambda cl=c: self._abrir_clipe(cl)).pack(side="left")
            ctk.CTkButton(botoes, text="⬇️ Baixar", fg_color=CARTAO2, hover_color=CARTAO,
                          command=lambda cl=c: self._baixar_clipe(cl)).pack(side="left", padx=(8, 0))
            ctk.CTkButton(botoes, text="📋 Título", fg_color=CARTAO2, hover_color=CARTAO,
                          command=lambda cl=c: self._copiar(cl, "titulo")).pack(side="left", padx=(8, 0))
            ctk.CTkButton(botoes, text="📋 Descrição", fg_color=CARTAO2, hover_color=CARTAO,
                          command=lambda cl=c: self._copiar(cl, "descricao")).pack(side="left", padx=(8, 0))

        self.combo_publicar["values"] = ["Clipe %d — %s" % (i + 1, (c.get("video_title_for_youtube_short") or "")[:50])
                                         for i, c in enumerate(clipes)]
        if clipes:
            self.combo_publicar.set(self.combo_publicar["values"][0])
            primeiro = clipes[0]
            self.titulo_publicar.delete(0, "end")
            self.titulo_publicar.insert(0, primeiro.get("video_title_for_youtube_short") or "")
            self.descricao_publicar.delete("1.0", "end")
            self.descricao_publicar.insert("1.0", primeiro.get("video_description_for_tiktok")
                                           or primeiro.get("video_description_for_instagram") or "")
        self._mostrar_passo("resultados")

    def _pasta_downloads(self):
        pasta = os.path.join(os.path.expanduser("~"), "Downloads", "OpenShorts")
        os.makedirs(pasta, exist_ok=True)
        return pasta

    def _baixar_clipe(self, clipe):
        if self._demo_ativo():
            caminho = clipe.get("_demo_arquivo")
            if caminho and os.path.isfile(caminho):
                self._abrir_arquivo(caminho)
            else:
                messagebox.showinfo(TITULO, "No modo demonstração, o clipe é o vídeo de exemplo do repositório.")
            return
        destino = filedialog.asksaveasfilename(
            title="Salvar clipe", initialdir=self._pasta_downloads(),
            initialfile="clipe.mp4", defaultextension=".mp4",
            filetypes=[("Vídeo MP4", "*.mp4"), ("Todos os arquivos", "*.*")])
        if not destino:
            return
        try:
            self._cliente().baixar_clipe(clipe, destino)
            self.feedback_resultados.configure(text="Salvo em %s" % destino)
        except ErroOpenShorts as e:
            messagebox.showerror(TITULO, str(e))

    def _abrir_clipe(self, clipe):
        if self._demo_ativo():
            caminho = clipe.get("_demo_arquivo")
            if caminho and os.path.isfile(caminho):
                self._abrir_arquivo(caminho)
            else:
                messagebox.showinfo(TITULO, "Vídeo de demonstração não encontrado ao lado do programa.")
            return
        destino = os.path.join(self._pasta_downloads(), "clipe_aberto.mp4")
        try:
            self._cliente().baixar_clipe(clipe, destino)
            self._abrir_arquivo(destino)
        except ErroOpenShorts as e:
            messagebox.showerror(TITULO, str(e))

    @staticmethod
    def _abrir_arquivo(caminho):
        import webbrowser
        if sys.platform.startswith("win"):
            os.startfile(caminho)  # noqa: S606 - arquivo baixado pelo próprio usuário
        elif sys.platform == "darwin":
            subprocess.Popen(["open", caminho])
        else:
            webbrowser.open("file://" + caminho)

    def _baixar_tudo(self):
        if self._demo_ativo():
            messagebox.showinfo(TITULO, "No modo demonstração não há arquivos para baixar em ZIP.")
            return
        if not self.job_id:
            messagebox.showinfo(TITULO, "Gere um clipe primeiro.")
            return
        destino = filedialog.asksaveasfilename(
            title="Salvar ZIP com todos os clipes", initialdir=self._pasta_downloads(),
            initialfile="openshorts_clipes.zip", defaultextension=".zip",
            filetypes=[("Arquivo ZIP", "*.zip")])
        if not destino:
            return
        try:
            self._cliente().baixar_zip(self.job_id, destino)
            self.feedback_resultados.configure(text="ZIP salvo em %s" % destino)
        except ErroOpenShorts as e:
            messagebox.showerror(TITULO, str(e))

    def _copiar(self, clipe, campo):
        if campo == "titulo":
            texto = clipe.get("video_title_for_youtube_short") or clipe.get("title") or ""
        else:
            texto = (clipe.get("video_description_for_tiktok")
                     or clipe.get("video_description_for_instagram") or clipe.get("description") or "")
        self.raiz.clipboard_clear()
        self.raiz.clipboard_append(texto)
        self.feedback_resultados.configure(text="Copiado! Cole onde quiser.")

    def _novo(self):
        self.parar_poll = True
        self.job_id = None
        self.clipes = []
        self.barra.set(0)
        self.texto_progresso.configure(text="")
        self._mostrar_passo("video")

    # ---- passo 6: publicar -------------------------------------------------------------
    def _painel_publicar(self):
        p = self.paineis["publicar"]
        self._titulo(p, "Publicar nas redes sociais (opcional)",
                     "Envie um clipe direto para as redes usando sua chave do Upload-Post "
                     "(aba Configuração). Sem a chave, baixe o vídeo e publique manualmente.")
        self._rotulo(p, "Qual clipe publicar?")
        self.combo_publicar = ctk.CTkComboBox(p, values=["— gere um clipe primeiro —"])
        self.combo_publicar.pack(fill="x", padx=20)

        self._rotulo(p, "Redes sociais")
        grade = ctk.CTkFrame(p, fg_color="transparent")
        grade.pack(fill="x", padx=20)
        self.redes_vars = {}
        for i, (valor, rotulo) in enumerate(PLATAFORMAS):
            var = tk.BooleanVar(value=valor in ("tiktok", "instagram", "youtube"))
            self.redes_vars[valor] = var
            ctk.CTkCheckBox(grade, text=rotulo, variable=var).grid(row=i // 4, column=i % 4, sticky="w", padx=(0, 18), pady=3)

        self._rotulo(p, "Título / legenda")
        self.titulo_publicar = ctk.CTkEntry(p, placeholder_text="Ex.: 3 erros que você comete no YouTube 😳")
        self.titulo_publicar.pack(fill="x", padx=20)
        self._rotulo(p, "Descrição")
        self.descricao_publicar = ctk.CTkTextbox(p, height=90, fg_color=CARTAO2)
        self.descricao_publicar.pack(fill="x", padx=20)

        linha = ctk.CTkFrame(p, fg_color="transparent")
        linha.pack(fill="x", padx=20, pady=(16, 0))
        ctk.CTkButton(linha, text="🚀  Publicar agora", fg_color=DESTAQUE,
                      hover_color=DESTAQUE_HOVER, height=42, command=self._publicar).pack(side="left")
        self.feedback_publicar = ctk.CTkLabel(linha, text="", text_color=TEXTO_SUAVE)
        self.feedback_publicar.pack(side="left", padx=(12, 0))

    def _publicar(self):
        if self._demo_ativo():
            messagebox.showinfo(TITULO, "Modo demonstração: a publicação é simulada e nada é enviado.")
            return
        if not self.job_id or not self.clipes:
            messagebox.showwarning(TITULO, "Gere um clipe primeiro (abas Vídeo, Opções e Processar).")
            return
        try:
            indice = self.combo_publicar["values"].index(self.combo_publicar.get())
        except ValueError:
            indice = -1
        if indice < 0 or indice >= len(self.clipes):
            messagebox.showwarning(TITULO, "Escolha qual clipe publicar.")
            return
        redes = [k for k, v in self.redes_vars.items() if v.get()]
        if not redes:
            messagebox.showwarning(TITULO, "Marque pelo menos uma rede social.")
            return
        self._salvar_config()
        cliente = self._cliente()
        titulo = self.titulo_publicar.get().strip()
        descricao = self.descricao_publicar.get("1.0", "end").strip()
        self.feedback_publicar.configure(text="Publicando…")

        def trabalho():
            try:
                cliente.publicar(self.job_id, indice, redes, titulo, descricao)
                self.fila.put(("publicado", ", ".join(redes)))
            except ErroOpenShorts as e:
                self.fila.put(("erro_publicar", str(e)))
        threading.Thread(target=trabalho, daemon=True).start()

    # ---- fila de mensagens (threads -> interface) ----------------------------------
    def _processar_fila(self):
        while True:
            try:
                msg = self.fila.get_nowait()
            except queue.Empty:
                break
            tipo = msg[0]
            if tipo == "conexao":
                _, ok, texto = msg
                self.feedback_config.configure(text=texto)
                if ok:
                    self._definir_status("servidor conectado", OK)
                    self.banner.pack_forget()
                else:
                    self._definir_status("servidor não encontrado", ERRO)
                    if not self._demo_ativo():
                        self.banner.pack(fill="x", padx=16, pady=(6, 0))
            elif tipo == "servidor_espera":
                self._definir_status(msg[1], AVISO)
                try:
                    self.feedback_config.configure(text=msg[1])
                except Exception:
                    pass
            elif tipo == "servidor_erro":
                self._definir_status("servidor não encontrado", ERRO)
                self.feedback_config.configure(text="Erro ao iniciar: " + msg[1][:300])
                messagebox.showerror(TITULO, msg[1])
            elif tipo == "job":
                self.job_id = msg[1]
                self.parar_poll = False
                self.texto_progresso.configure(text="Trabalho criado! Aguardando na fila… (ID: %s)" % self.job_id)
                self._log("Trabalho %s criado." % self.job_id)
                threading.Thread(target=self._poll_trabalho, args=(self.job_id,), daemon=True).start()
            elif tipo == "status":
                dados = msg[1]
                for linha in dados.get("logs") or []:
                    self._log(linha)
                st = dados.get("status")
                if st == "queued":
                    pos = (dados.get("queue") or {}).get("position")
                    self.barra.set(0.05)
                    self.texto_progresso.configure(text="Na fila…" + (" Posição: %s." % pos if pos else ""))
                elif st == "processing":
                    self.barra.set(0.5)
                    self.texto_progresso.configure(text="Processando… transcrevendo, escolhendo trechos e renderizando.")
                elif st in ("complete", "completed", "done"):
                    self.barra.set(1)
                    clipes = ((dados.get("result") or {}).get("clipes")) or []
                    self.texto_progresso.configure(text="Concluído! %d clipe(s) gerado(s)." % len(clipes))
                    self.btn_gerar.configure(state="normal")
                    self._mostrar_clipes(clipes)
                elif st in ("failed", "error"):
                    self.barra.set(1)
                    self.texto_progresso.configure(text="O processamento falhou. Veja o registro acima.")
                    self.btn_gerar.configure(state="normal")
            elif tipo == "demo_passo":
                _, i, passo = msg
                self._log(passo)
                self.barra.set((i + 1) / len(PASSOS_DEMO))
                self.texto_progresso.configure(text=passo)
            elif tipo == "clipes":
                self.btn_gerar.configure(state="normal")
                self._mostrar_clipes(msg[1])
                self.feedback_gerar.configure(text="Demonstração concluída! Para gerar de verdade, inicie o servidor.")
            elif tipo == "erro_gerar":
                self.btn_gerar.configure(state="normal")
                self.feedback_gerar.configure(text="Erro: %s" % msg[1])
                messagebox.showerror(TITULO, msg[1])
            elif tipo == "publicado":
                self.feedback_publicar.configure(text="Publicação enviada para: %s! 🎉" % msg[1])
            elif tipo == "erro_publicar":
                self.feedback_publicar.configure(text="Erro: %s" % msg[1])
        self.raiz.after(120, self._processar_fila)

    # ---- ajuda / sobre ---------------------------------------------------------------
    def _abrir_ajuda(self):
        janela = ctk.CTkToplevel(self.raiz)
        janela.title("Como usar — OpenShorts em Português")
        janela.geometry("760x560")
        texto = ctk.CTkTextbox(janela, fg_color=CARTAO2)
        texto.insert("1.0", GUIA_TEXTO)
        texto.configure(state="disabled")
        texto.pack(fill="both", expand=True, padx=12, pady=12)

    def _ao_fechar(self):
        self.parar_poll = True
        self._salvar_config()
        self.raiz.destroy()


def main():
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    raiz = ctk.CTk()
    App(raiz)
    raiz.mainloop()


if __name__ == "__main__":
    main()
