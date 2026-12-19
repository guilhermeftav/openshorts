# OpenShorts em Português — Aplicativo de Desktop

Um **programa com janela própria e visual moderno** (tema escuro, igual ao da
interface web) para transformar vídeos longos em Shorts virais — **sem
navegador** e **sem link do YouTube**: você envia apenas arquivos de vídeo do
seu computador.

> A interface web em `../interface-pt/` continua existindo — esta pasta é a
> versão programa. As duas falam com o mesmo servidor OpenShorts.

---

## Como gerar o programa (`.exe` no Windows)

### Pré-requisitos (uma única vez)

- **Python** instalado: [python.org/downloads](https://www.python.org/downloads)
  — na primeira tela do instalador, marque **"Add python.exe to PATH"**.
- **Docker Desktop** aberto (para o servidor OpenShorts — o programa sobe ele
  sozinho, ver abaixo).

### Gerar com um duplo clique

1. Abra a pasta `desktop/` deste repositório no Explorador de Arquivos
2. Dê **duplo clique** em **`build-windows.bat`**
3. Aguarde 1–2 minutos. Quando terminar, a pasta `dist/` abre sozinha com o programa:
   ```
   dist\OpenShortsPT.exe
   ```
4. Copie o `OpenShortsPT.exe` para onde quiser (Área de Trabalho, por exemplo) e abra com duplo clique. **Não precisa de navegador!**

> No Mac/Linux, o equivalente é rodar `bash build.sh` na pasta `desktop/` —
> o programa sai em `dist/OpenShortsPT`.

### Só quer testar sem gerar o `.exe`?

Dê duplo clique em **`run-windows.bat`** (ou rode `pip install customtkinter`
e depois `python openshorts_desktop.py` na pasta `desktop/`).

---

## Como o programa funciona (ele faz quase tudo sozinho)

Ao abrir, o programa:

1. **Verifica o servidor automaticamente** — se estiver rodando, mostra
   "● servidor conectado" no topo.
2. **Se o servidor estiver parado**, aparece um aviso com o botão
   **"▶ Iniciar servidor"**: o programa sobe o Docker sozinho na pasta do
   repositório (se não encontrar a pasta, ele pede para você escolhê-la uma
   vez) e aguarda o servidor responder.
3. Você escolhe o vídeo, ajusta as opções e clica em **Gerar Shorts agora**.

### Dentro do programa — 6 passos no menu lateral

| Passo | O que fazer |
|---|---|
| **1 · Configuração** | Cole a chave grátis do Gemini ([aistudio.google.com/app/apikey](https://aistudio.google.com/app/apikey)), clique em **Testar conexão**. (Opcional) Cole a chave do Upload-Post para publicar nas redes. |
| **2 · Vídeo** | Clique em **Escolher vídeo…** e selecione um arquivo do seu computador (mínimo de 45 segundos). Marque a confirmação de direitos. |
| **3 · Opções** | Deixe o padrão (vertical 9:16, 5 clipes, 15–60 s, legendas e gancho ligados) ou ajuste. |
| **4 · Processar** | Clique em **Gerar Shorts agora** e acompanhe a barra e o registro. |
| **5 · Resultados** | Cada clipe tem botões **Abrir** (toca no player do seu computador), **Baixar**, **Copiar título/descrição**. Também há **Baixar todos (ZIP)**. |
| **6 · Publicar** | (Opcional) Escolha o clipe e as redes (TikTok, Instagram, YouTube…) e clique em **Publicar agora**. |

As chaves ficam salvas no seu computador (`~/.openshorts_pt.json`) — você só
digita uma vez.

### Sem servidor para testar?

Na aba **1 · Configuração**, marque **"Modo demonstração"**: o programa simula
o processamento com o vídeo de demonstração que já vem no repositório
(`demo-openshorts.mp4`, incluído no `.exe`).

---

## Arquivos desta pasta

| Arquivo | O que é |
|---|---|
| `openshorts_desktop.py` | O programa **inteiro em um único arquivo** (janela moderna + conversa com o servidor) — por isso o `.exe` nunca fica sem nenhuma parte |
| `api_client.py` | Versão separada da conversa com o servidor (referência/testes; o programa não depende dela) |
| `build-windows.bat` | **Duplo clique → gera `dist\OpenShortsPT.exe`** |
| `build.sh` | Gera o programa no Mac/Linux |
| `run-windows.bat` | Abre o programa sem empacotar (teste rápido) |
| `requirements-build.txt` | `customtkinter` (visual) + `pyinstaller` (empacotar) |

## Problemas comuns

| Sintoma | Solução |
|---|---|
| "Python não foi encontrado" ao gerar | Instale em python.org marcando **"Add python.exe to PATH"** e reabra o terminal |
| "Servidor não encontrado" | Clique em **Iniciar servidor** no topo do programa (abra o Docker Desktop antes, se ele não estiver aberto) |
| "Chave inválida" | Cole a chave do Gemini no passo 1 e clique em **Testar conexão** |
| O `.exe` não abre | Verifique se o antivírus não bloqueou; baixe de novo e rode `build-windows.bat` |
| Quero distribuir para outras pessoas | Basta enviar o arquivo `OpenShortsPT.exe` — cada pessoa precisa só do Docker + chave do Gemini |
