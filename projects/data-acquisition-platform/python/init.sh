#!/bin/sh
# Rebuilds the platform virtual environment. Runs on macOS and Raspberry Pi OS.
set -eu

cd "$(dirname "$0")"

usage() {
  echo "Usage: ./init.sh dev" >&2
  echo "       ./init.sh services [--venv-root <directory>] [--constraints-dir <directory>]" >&2
  exit 1
}

if command -v uv >/dev/null 2>&1; then
  USE_UV=1
else
  USE_UV=0
  if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
    echo "Python 3.12 or newer is required. Found: $(python3 --version 2>&1)" >&2
    exit 1
  fi
fi

create_venv() {
  if [ -L "$1" ]; then
    echo "Refusing to replace managed virtual environment symlink: $1" >&2
    echo "Use deploy.sh to update the Raspberry Pi runtime environment." >&2
    exit 1
  fi
  rm -rf "$1"
  if [ "$USE_UV" = 1 ]; then
    uv venv -q "$1"
  else
    python3 -m venv "$1"
  fi
}

prepare_egg_info_dirs() {
  for package in "$@"; do
    mkdir -p "$package/build"
  done
}

install_into() {
  venv=$1
  constraint_file=$2
  shift 2
  if [ -n "$constraint_file" ]; then
    set -- -c "$constraint_file" "$@"
  fi
  if [ "$USE_UV" = 1 ]; then
    uv pip install -q --python "$venv/bin/python" "$@"
  else
    "$venv/bin/python" -m pip install -q --disable-pip-version-check "$@"
  fi
}

init_dev() {
  create_venv .venv
  prepare_egg_info_dirs shared acquisition web notifications
  install_into .venv "" -r requirements-dev.txt
  echo "Built .venv ($(.venv/bin/python --version))"
}

init_services() {
  install_root=.
  constraints_dir=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --venv-root)
        [ $# -ge 2 ] || usage
        install_root=$2
        shift 2
        ;;
      --constraints-dir)
        [ $# -ge 2 ] || usage
        constraints_dir=$2
        shift 2
        ;;
      *)
        echo "Unknown option: $1" >&2
        usage
        ;;
    esac
  done
  case "$install_root" in
    /*) ;;
    *) install_root="$(pwd)/$install_root" ;;
  esac
  if [ -n "$constraints_dir" ]; then
    case "$constraints_dir" in
      /*) ;;
      *) constraints_dir="$(pwd)/$constraints_dir" ;;
    esac
  fi
  mkdir -p "$install_root"
  venv="$install_root/.venv"
  constraint_file=""
  if [ -n "$constraints_dir" ] && [ -s "$constraints_dir/.environment.txt" ]; then
    constraint_file="$constraints_dir/.environment.txt"
  fi
  create_venv "$venv"
  prepare_egg_info_dirs shared acquisition web notifications
  install_into "$venv" "$constraint_file" ./shared ./acquisition ./web ./notifications
  echo "Built $venv ($("$venv/bin/python" --version))"
}

copy_env_template() {
  if [ -f .env ]; then
    echo "Kept existing .env"
  else
    cp .env.example .env
    echo "Created .env from .env.example. Add credentials before starting notifications or enrolling ESP32 nodes."
  fi
}

copy_config_template() {
  if [ -f config.json ]; then
    echo "Kept existing config.json"
  else
    cp config.example.json config.json
    echo "Created config.json from config.example.json. Configure local instruments and email recipients before starting the services."
  fi
}

[ $# -ge 1 ] || usage
mode=$1
shift

case "$mode" in
  dev) init_dev ;;
  services)
    init_services "$@"
    echo "Next: install the units in ../deploy. See docs/getting-started/setting-up-web-server."
    ;;
  *) usage ;;
esac

copy_env_template
copy_config_template
