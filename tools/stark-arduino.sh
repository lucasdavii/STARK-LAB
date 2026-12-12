#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/.stark-arduino.env"
WORK_ROOT="$ROOT/.arduino-work"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "ERRO: configuração ausente: $ENV_FILE" >&2
  exit 2
fi

# shellcheck disable=SC1090
source "$ENV_FILE"

resolve_cli() {
  if [[ -n "${STARK_ARDUINO_CLI:-}" && -x "${STARK_ARDUINO_CLI}" ]]; then
    printf '%s\n' "$STARK_ARDUINO_CLI"
    return
  fi
  if command -v arduino-cli >/dev/null 2>&1; then
    command -v arduino-cli
    return
  fi
  local candidate
  for candidate in /var/lib/flatpak/app/cc.arduino.IDE2/*/stable/*/files/arduino-ide/resources/app/lib/backend/resources/arduino-cli; do
    if [[ -x "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return
    fi
  done
  echo "ERRO: Arduino CLI não encontrado. O Arduino IDE não foi removido; confirme sua instalação." >&2
  exit 3
}

CLI="$(resolve_cli)"
CLI_BASE=()
if [[ -n "${STARK_ARDUINO_CONFIG:-}" && -f "${STARK_ARDUINO_CONFIG}" ]]; then
  CLI_BASE+=(--config-file "$STARK_ARDUINO_CONFIG")
fi

FQBN="${STARK_FQBN:-esp32:esp32:esp32}"
PORT="${STARK_PORT:-}"
BAUD="${STARK_BAUD:-115200}"
JOBS="${STARK_JOBS:-1}"
SKETCH_SETTING="${STARK_SKETCH:-firmware/stark_lab_bancada/stark_lab_bancada.ino}"

if [[ "$SKETCH_SETTING" = /* ]]; then
  SKETCH="$SKETCH_SETTING"
else
  SKETCH="$ROOT/$SKETCH_SETTING"
fi
SKETCH_DIR="$(dirname -- "$SKETCH")"
SKETCH_KEY="${SKETCH_DIR#"$ROOT"/}"
SKETCH_KEY="${SKETCH_KEY//\//_}"
BUILD_PATH="$WORK_ROOT/build/$SKETCH_KEY"

update_setting() {
  local key="$1" value="$2" encoded tmp
  encoded="$(printf '%q' "$value")"
  tmp="$(mktemp "$ROOT/.stark-env.XXXXXX")"
  awk -v key="$key" -v value="$encoded" '
    BEGIN { found=0 }
    $0 ~ ("^" key "=") { print key "=" value; found=1; next }
    { print }
    END { if (!found) print key "=" value }
  ' "$ENV_FILE" > "$tmp"
  mv -- "$tmp" "$ENV_FILE"
}

require_sketch() {
  if [[ ! -f "$SKETCH" ]]; then
    echo "ERRO: sketch selecionado não existe: $SKETCH" >&2
    echo "Execute a tarefa 'ESP32 — Selecionar sketch'." >&2
    exit 4
  fi
  local expected="$SKETCH_DIR/$(basename -- "$SKETCH_DIR").ino"
  if [[ "$SKETCH" != "$expected" ]]; then
    echo "ERRO: o arquivo principal precisa ter o mesmo nome da pasta." >&2
    echo "Esperado: $expected" >&2
    exit 5
  fi
}

require_port() {
  if [[ -z "$PORT" ]]; then
    echo "ERRO: nenhuma porta selecionada." >&2
    echo "Conecte a ESP32 e execute 'ESP32 — Selecionar porta'." >&2
    exit 6
  fi
  if [[ ! -e "$PORT" ]]; then
    echo "ERRO: a porta configurada não existe agora: $PORT" >&2
    exit 7
  fi
}

require_port_free() {
  require_port
  if command -v fuser >/dev/null 2>&1 && fuser "$PORT" >/dev/null 2>&1; then
    echo "ERRO: a porta $PORT já está em uso." >&2
    echo "Feche o Monitor Serial e pare o JARVIS antes de continuar." >&2
    fuser -v "$PORT" >&2 || true
    exit 8
  fi
}

compile_sketch() {
  require_sketch
  mkdir -p -- "$BUILD_PATH"
  echo "Sketch: $SKETCH"
  echo "Placa:  $FQBN | jobs: $JOBS"
  "$CLI" "${CLI_BASE[@]}" compile \
    --fqbn "$FQBN" \
    --jobs "$JOBS" \
    --build-path "$BUILD_PATH" \
    "$SKETCH_DIR"
}

compile_and_upload() {
  require_sketch
  require_port_free
  mkdir -p -- "$BUILD_PATH"
  echo "O upload só começará se a compilação atual terminar sem erro."
  "$CLI" "${CLI_BASE[@]}" compile \
    --fqbn "$FQBN" \
    --jobs "$JOBS" \
    --build-path "$BUILD_PATH" \
    --port "$PORT" \
    --upload \
    "$SKETCH_DIR"
}

select_sketch() {
  local sketches=() item index choice relative
  while IFS= read -r -d '' item; do sketches+=("$item"); done < <(find "$ROOT/firmware" -type f -name '*.ino' -print0 | sort -z)
  if ((${#sketches[@]} == 0)); then
    echo "Nenhum sketch encontrado em $ROOT/firmware" >&2
    exit 9
  fi
  echo "Selecione o sketch:"
  for index in "${!sketches[@]}"; do
    relative="${sketches[$index]#"$ROOT"/}"
    printf '  %2d) %s\n' "$((index+1))" "$relative"
  done
  read -r -p "Número: " choice
  if [[ ! "$choice" =~ ^[0-9]+$ ]] || ((choice < 1 || choice > ${#sketches[@]})); then
    echo "Seleção inválida." >&2
    exit 10
  fi
  relative="${sketches[$((choice-1))]#"$ROOT"/}"
  update_setting STARK_SKETCH "$relative"
  echo "Sketch selecionado: $relative"
}

detect_ports() {
  echo "Detecção do Arduino CLI:"
  "$CLI" "${CLI_BASE[@]}" board list || true
  echo
  echo "Dispositivos seriais visíveis:"
  local found=0 dev
  for dev in /dev/ttyACM* /dev/ttyUSB*; do
    [[ -e "$dev" ]] || continue
    ls -l -- "$dev"
    found=1
  done
  if ((found == 0)); then
    echo "Nenhuma /dev/ttyACM* ou /dev/ttyUSB* encontrada."
  fi
}

select_port() {
  local ports=() dev index choice manual
  for dev in /dev/ttyACM* /dev/ttyUSB*; do
    [[ -e "$dev" ]] && ports+=("$dev")
  done
  if ((${#ports[@]} > 0)); then
    echo "Selecione a porta:"
    for index in "${!ports[@]}"; do printf '  %2d) %s\n' "$((index+1))" "${ports[$index]}"; done
    printf '   0) Informar manualmente\n'
    read -r -p "Número: " choice
    if [[ "$choice" =~ ^[0-9]+$ ]] && ((choice >= 1 && choice <= ${#ports[@]})); then
      update_setting STARK_PORT "${ports[$((choice-1))]}"
      echo "Porta selecionada: ${ports[$((choice-1))]}"
      return
    fi
  fi
  read -r -p "Porta completa (ex.: /dev/ttyUSB0): " manual
  if [[ -z "$manual" ]]; then
    echo "Porta não alterada." >&2
    exit 11
  fi
  update_setting STARK_PORT "$manual"
  echo "Porta configurada: $manual"
}

diagnose() {
  echo "STARK LAB — diagnóstico Arduino/ESP32"
  echo "Sistema: $(. /etc/os-release && printf '%s %s' "$PRETTY_NAME" "$(uname -m)")"
  echo "CPU(s): $(nproc)"
  free -h | sed -n '1,3p'
  echo "CLI: $CLI"
  "$CLI" "${CLI_BASE[@]}" version
  echo "Configuração: ${STARK_ARDUINO_CONFIG:-padrão}"
  echo "FQBN: $FQBN"
  echo "Sketch: $SKETCH"
  echo "Porta: ${PORT:-não selecionada}"
  echo "Baud: $BAUD | jobs: $JOBS"
  echo "Build incremental: $BUILD_PATH"
  echo
  "$CLI" "${CLI_BASE[@]}" core list
  echo
  "$CLI" "${CLI_BASE[@]}" lib list
  echo
  detect_ports
  if ! id -nG | tr ' ' '\n' | grep -qx dialout; then
    echo
    echo "AVISO: o usuário não pertence ao grupo dialout; valide a permissão quando a ESP32 estiver conectada."
  fi
}

clean_work() {
  case "$WORK_ROOT" in
    "$ROOT/.arduino-work") ;;
    *) echo "ERRO: caminho de limpeza recusado: $WORK_ROOT" >&2; exit 12 ;;
  esac
  if [[ -d "$WORK_ROOT" ]]; then
    find "$WORK_ROOT" -mindepth 1 -delete
  fi
  mkdir -p -- "$WORK_ROOT/build"
  echo "Arquivos temporários removidos de: $WORK_ROOT"
}

action="${1:-help}"
case "$action" in
  compile) compile_sketch ;;
  upload|compile-upload) compile_and_upload ;;
  monitor)
    require_port_free
    echo "Monitor em $PORT a $BAUD baud. Envie texto e pressione Enter; Ctrl+C encerra e libera a porta."
    exec "$CLI" "${CLI_BASE[@]}" monitor --port "$PORT" --config "baudrate=$BAUD"
    ;;
  ports) detect_ports ;;
  select-port) select_port ;;
  select-sketch) select_sketch ;;
  libraries) "$CLI" "${CLI_BASE[@]}" lib list ;;
  cores) "$CLI" "${CLI_BASE[@]}" core list; "$CLI" "${CLI_BASE[@]}" board details --fqbn "$FQBN" ;;
  clean) clean_work ;;
  diagnose) diagnose ;;
  show)
    echo "Sketch: $SKETCH"
    echo "FQBN: $FQBN"
    echo "Porta: ${PORT:-não selecionada}"
    echo "Baud: $BAUD | jobs: $JOBS"
    ;;
  cli)
    shift
    exec "$CLI" "${CLI_BASE[@]}" "$@"
    ;;
  *)
    echo "Uso: $0 {select-sketch|compile|select-port|ports|upload|compile-upload|monitor|libraries|cores|clean|diagnose|show|cli}" >&2
    exit 13
    ;;
esac
