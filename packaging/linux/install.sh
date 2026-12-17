#!/bin/sh
# Daflingo setup for Linux, run from the unpacked download:  ./install.sh
#   1. copies the app (the "app" folder beside this file) to ~/.local/share/daflingo/app
#   2. adds Daflingo to the applications menu and a `daflingo` command in ~/.local/bin
#   3. checks Tesseract OCR with Hebrew and the libraries the window needs, and
#      offers to install what is missing with your package manager (asks first)
#   4. asks for your Claude and/or OpenAI API key and keeps it in your keyring
#      (the same place as the app's Settings > API keys)
# Run it again to update: your books and settings are kept (they live elsewhere).
set -e
here=$(cd "$(dirname "$0")" && pwd)
src="$here/app"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
dest="$data/daflingo/app"
exe="$dest/Preserved Translations"

echo "============================================"
echo "  Daflingo setup"
echo "============================================"
if [ ! -x "$src/Preserved Translations" ]; then
    echo "The 'app' folder is missing. Unpack the whole download first, then run ./install.sh from it."
    exit 1
fi

echo "[1/4] Copying Daflingo to $dest ..."
pkill -f "$dest/Preserved Translations" 2>/dev/null || true
rm -rf "$dest"
mkdir -p "$dest"
cp -a "$src/." "$dest/"

echo "[2/4] Adding Daflingo to the applications menu..."
mkdir -p "$data/applications" "$data/icons/hicolor/256x256/apps" "$HOME/.local/bin"
cp "$here/daflingo.png" "$data/icons/hicolor/256x256/apps/daflingo.png"
cat > "$data/applications/daflingo.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Daflingo
Comment=Translate scanned books, page by page
Exec="$exe" %F
Icon=daflingo
Terminal=false
Categories=Office;Education;
MimeType=application/pdf;application/zip;
StartupWMClass=Preserved Translations
DESKTOP
ln -sf "$exe" "$HOME/.local/bin/daflingo"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$data/applications" 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "$data/icons/hicolor" 2>/dev/null || true

echo "[3/4] Checking Tesseract OCR (it reads the pages) and the window libraries..."
pkgs=""
if command -v apt-get >/dev/null 2>&1; then pm=apt
elif command -v dnf >/dev/null 2>&1; then pm=dnf
elif command -v pacman >/dev/null 2>&1; then pm=pacman
elif command -v zypper >/dev/null 2>&1; then pm=zypper
else pm=""; fi
need() {  # need APT DNF PACMAN ZYPPER
    case $pm in apt) pkgs="$pkgs $1";; dnf) pkgs="$pkgs $2";; pacman) pkgs="$pkgs $3";; zypper) pkgs="$pkgs $4";; esac
}
# Daflingo reads with both the English (eng) and Hebrew (heb) language data
if ! command -v tesseract >/dev/null 2>&1; then
    need "tesseract-ocr tesseract-ocr-eng tesseract-ocr-heb" "tesseract tesseract-langpack-eng tesseract-langpack-heb" \
         "tesseract tesseract-data-eng tesseract-data-heb" \
         "tesseract-ocr tesseract-ocr-traineddata-english tesseract-ocr-traineddata-hebrew"
else
    langs=$(tesseract --list-langs 2>/dev/null)
    printf '%s\n' "$langs" | grep -qx eng || need tesseract-ocr-eng tesseract-langpack-eng tesseract-data-eng tesseract-ocr-traineddata-english
    printf '%s\n' "$langs" | grep -qx heb || need tesseract-ocr-heb tesseract-langpack-heb tesseract-data-heb tesseract-ocr-traineddata-hebrew
fi
# Qt 6 draws windows through xcb and needs libxcb-cursor, which some desktops lack
has_lib() { ldconfig -p 2>/dev/null | grep -q "$1"; }
has_lib libxcb-cursor.so.0 || need libxcb-cursor0 xcb-util-cursor xcb-util-cursor libxcb-cursor0
if [ -n "$pkgs" ]; then
    case $pm in
        apt) cmd="sudo apt-get install -y$pkgs";;
        dnf) cmd="sudo dnf install -y$pkgs";;
        pacman) cmd="sudo pacman -S --needed$pkgs";;
        zypper) cmd="sudo zypper install -y$pkgs";;
    esac
    echo "      Missing:$pkgs"
    printf "      Install them now with \"%s\"? [Y/n] " "$cmd"
    read ans || ans=n
    case $ans in [Nn]*) echo "      Skipped. Run that command yourself later.";; *) $cmd || echo "      That did not work; run it yourself later.";; esac
elif [ -z "$pm" ] && ! command -v tesseract >/dev/null 2>&1; then
    echo "      Tesseract OCR is not installed. Install tesseract with the English and Hebrew language data"
    echo "      from your distribution's packages, then open Daflingo."
fi
command -v tesseract >/dev/null 2>&1 && echo "      Tesseract: $(command -v tesseract)"

echo "[4/4] Your AI key"
echo "      Daflingo translates with your own key, and you pay the provider only for what you use."
echo "      Paste a key and press Enter, or just press Enter to skip (you can add keys later in"
echo "      the app under Settings > API keys; other services such as Gemini are there too)."
ask_key() {  # ask_key BACKEND LABEL
    printf "      %s: " "$2"
    stty -echo 2>/dev/null || true
    read key || key=""
    stty echo 2>/dev/null || true
    echo
    if [ -n "$key" ]; then
        printf '%s\n' "$key" | "$exe" set-key "$1" | sed 's/^/      /' || true
    fi
    key=""
}
ask_key anthropic "Claude (Anthropic) key, starts with sk-ant-"
ask_key openai "OpenAI (ChatGPT) key, starts with sk-"

echo
echo "Done. Open Daflingo from your applications menu, or run: daflingo"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "(~/.local/bin is not on your PATH; the menu entry works anyway.)";; esac
