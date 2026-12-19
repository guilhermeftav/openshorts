#!/usr/bin/env bash
# OpenShorts em Português — gera o executável no Mac/Linux.
# Uso:  bash build.sh
set -e
cd "$(dirname "$0")"

echo "Instalando as bibliotecas (visual + empacotador)..."
python3 -m pip install --upgrade pyinstaller customtkinter

echo "Gerando o executável..."
python3 -m PyInstaller --clean --onefile --windowed --name OpenShortsPT \
  --collect-all customtkinter \
  --add-data "../demo-openshorts.mp4:." openshorts_desktop.py

echo ""
echo "PRONTO! O programa está em: dist/OpenShortsPT"
echo "Copie esse arquivo para onde quiser e abra com duplo clique."
