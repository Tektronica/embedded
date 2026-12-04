#!/bin/sh
# Stages a shared runtime environment, then switches systemd to it with rollback on failure.
set -eu

TIMERS="data-acquisition-digest.timer data-acquisition-alarm.timer"
BOOT_UNITS="data-acquisition-boot.service"
UNITS="data-acquisition.service data-acquisition-web.service data-acquisition-digest.service data-acquisition-alarm.service $TIMERS $BOOT_UNITS"
OBSOLETE_UNITS="weather-acquisition.service weather-web.service weather-digest.service weather-alarm.service weather-digest.timer weather-alarm.timer weather-boot.service weather-sensors.service"
STOP_UNITS="$UNITS $OBSOLETE_UNITS"
TIME_WAIT_UNIT=systemd-time-wait-sync.service
TIME_WAIT_DROPIN_DIR=/etc/systemd/system/systemd-time-wait-sync.service.d
UNIT_TEMPLATE_DIR=/home/pi/embedded/projects/data-acquisition-platform/python

maintenance_started=0
environment_switch_started=0
unit_install_started=0
deployment_succeeded=0
database_existed=0
database_path=""
database_backup=""
release_id=""
rollback_dir=""
enabled_units=""

usage() {
  echo "Usage: ./deploy.sh [--refresh-dependencies]" >&2
  exit 2
}

copy_database() {
  python3 - "$1" "$2" <<'PY'
import sqlite3
import sys

source = sqlite3.connect(sys.argv[1])
destination = sqlite3.connect(sys.argv[2])
try:
    source.backup(destination)
finally:
    destination.close()
    source.close()
PY
}

restore_database() {
  failed_database="${database_path}.failed-deploy-${release_id}"
  restore_path="${database_path}.rollback-${release_id}"
  if [ -f "$database_path" ]; then
    if copy_database "$database_path" "$failed_database"; then
      echo "Preserved the failed deployment database at $failed_database" >&2
    else
      echo "Could not preserve the failed deployment database at $failed_database." >&2
    fi
  fi
  if copy_database "$database_backup" "$restore_path"; then
    rm -f "$database_path-wal" "$database_path-shm"
    mv "$restore_path" "$database_path"
  else
    echo "Could not restore the pre-deploy database from $database_backup." >&2
  fi
}

freeze_environment() {
  if command -v uv >/dev/null 2>&1; then
    uv pip freeze --python "$1/bin/python"
  else
    "$1/bin/python" -m pip freeze
  fi
}

capture_unit_state() {
  state_dir=$1
  mkdir -p "$state_dir/units"
  : > "$state_dir/enabled"
  : > "$state_dir/active"
  for unit in $UNITS $OBSOLETE_UNITS $TIME_WAIT_UNIT; do
    state=$(systemctl is-enabled "$unit" 2>/dev/null || true)
    printf '%s %s\n' "$unit" "${state:-not-found}" >> "$state_dir/enabled"
    if systemctl is-active --quiet "$unit"; then
      printf '%s\n' "$unit" >> "$state_dir/active"
    fi
    if [ "$unit" != "$TIME_WAIT_UNIT" ]; then
      if [ -e "/etc/systemd/system/$unit" ]; then
        sudo cp -p "/etc/systemd/system/$unit" "$state_dir/units/$unit"
        sudo chown "$service_user" "$state_dir/units/$unit"
      fi
    fi
  done
  if [ -e "$TIME_WAIT_DROPIN_DIR/timeout.conf" ]; then
    sudo cp -p "$TIME_WAIT_DROPIN_DIR/timeout.conf" "$state_dir/timeout.conf"
    sudo chown "$service_user" "$state_dir/timeout.conf"
    printf 'present\n' > "$state_dir/timeout-dropin"
  else
    printf 'missing\n' > "$state_dir/timeout-dropin"
  fi
  for unit in $TIMERS $BOOT_UNITS; do
    if [ ! -e "/etc/systemd/system/$unit" ] || systemctl is-enabled --quiet "$unit"; then
      enabled_units="$enabled_units $unit"
    fi
  done
}

restore_unit_files() {
  state_dir=$1
  for unit in $UNITS $OBSOLETE_UNITS; do
    if [ -f "$state_dir/units/$unit" ]; then
      sudo install -o root -g root -m 0644 "$state_dir/units/$unit" "/etc/systemd/system/$unit"
    else
      sudo rm -f "/etc/systemd/system/$unit"
    fi
  done
  if [ -f "$state_dir/timeout-dropin" ] && [ "$(cat "$state_dir/timeout-dropin")" = "present" ]; then
    sudo mkdir -p "$TIME_WAIT_DROPIN_DIR"
    sudo install -o root -g root -m 0644 "$state_dir/timeout.conf" "$TIME_WAIT_DROPIN_DIR/timeout.conf"
  else
    sudo rm -f "$TIME_WAIT_DROPIN_DIR/timeout.conf"
    sudo rmdir "$TIME_WAIT_DROPIN_DIR" 2>/dev/null || true
  fi
}

restore_environment_link() {
  state_dir=$1
  stable=".venv"
  previous="$state_dir/previous-runtime"
  kind_file="$state_dir/environment-runtime"
  [ -f "$kind_file" ] || return 0
  if [ -L "$stable" ]; then
    rm -f "$stable"
  elif [ -e "$stable" ] && [ -d "$stable" ]; then
    rmdir "$stable" 2>/dev/null || true
  fi
  kind=$(cat "$kind_file")
  case "$kind" in
    symlink) ln -s "$(cat "$previous")" "$stable" ;;
    directory) mv "$previous" "$stable" ;;
    absent) ;;
  esac
}

restore_enabled_state() {
  state_dir=$1
  while read -r unit state; do
    if [ "$state" = "enabled" ]; then
      sudo systemctl enable "$unit" || true
    else
      sudo systemctl disable "$unit" || true
    fi
  done < "$state_dir/enabled"
}

remove_active_state() {
  unit=$1
  state_file=$2
  grep -Fvx "$unit" "$state_file" > "$state_file.tmp" || true
  mv "$state_file.tmp" "$state_file"
}

wait_for_one_shot() {
  unit=$1
  attempts=30
  while [ "$attempts" -gt 0 ]; do
    if ! systemctl is-active --quiet "$unit"; then
      return 0
    fi
    sleep 1
    attempts=$((attempts - 1))
  done
  return 1
}

restore_active_state() {
  state_dir=$1
  for unit in $STOP_UNITS; do
    if grep -Fxq "$unit" "$state_dir/active"; then
      sudo systemctl start "$unit" || true
    else
      sudo systemctl stop "$unit" || true
    fi
  done
}

remove_obsolete_units() {
  for unit in $OBSOLETE_UNITS; do
    state=$(systemctl is-enabled "$unit" 2>/dev/null || true)
    case "$state" in
      enabled|enabled-runtime|linked|linked-runtime|alias|indirect)
        sudo systemctl disable "$unit"
        ;;
      masked|masked-runtime)
        sudo systemctl unmask "$unit"
        ;;
    esac
    sudo rm -f "/etc/systemd/system/$unit"
  done
}

verify_obsolete_units_inactive() {
  for unit in $OBSOLETE_UNITS; do
    if systemctl is-active --quiet "$unit"; then
      echo "Obsolete unit is still active after cleanup: $unit" >&2
      return 1
    fi
    case "$(systemctl is-enabled "$unit" 2>/dev/null || true)" in
      enabled|enabled-runtime|linked|linked-runtime|alias|indirect|masked|masked-runtime)
        echo "Obsolete unit remains enabled or masked after cleanup: $unit" >&2
        return 1
        ;;
    esac
  done
}

rollback() {
  status=$?
  if [ "$deployment_succeeded" -eq 1 ] || [ "$maintenance_started" -eq 0 ]; then
    return
  fi
  trap - EXIT
  set +e
  echo "Deployment failed; restoring the previous service environments and systemd state." >&2
  for unit in $STOP_UNITS; do
    sudo systemctl stop "$unit" >/dev/null 2>&1
  done
  if [ "$database_existed" -eq 1 ] && [ -f "$database_backup" ]; then
    restore_database
  fi
  if [ "$environment_switch_started" -eq 1 ]; then
    restore_environment_link "$rollback_dir"
  fi
  if [ "$unit_install_started" -eq 1 ]; then
    restore_unit_files "$rollback_dir"
    sudo systemctl daemon-reload
  fi
  restore_enabled_state "$rollback_dir"
  restore_active_state "$rollback_dir"
  echo "Rollback attempted; inspect systemd and the preserved failed database before retrying." >&2
  exit "$status"
}

main() {
  refresh_dependencies=0
  if [ $# -gt 1 ]; then
    usage
  fi
  if [ $# -eq 1 ]; then
    [ "$1" = "--refresh-dependencies" ] || usage
    refresh_dependencies=1
  fi

  cd "$(dirname "$0")"
  python_dir=$(pwd)
  service_user=$(id -un)

  if [ "$(id -u)" -eq 0 ]; then
    echo "Run as the service user, not root." >&2
    exit 1
  fi
  if ! command -v systemctl >/dev/null 2>&1; then
    echo "systemctl not found. deploy.sh runs on the Pi only." >&2
    exit 1
  fi
  if [ -n "$(git -C "$python_dir" status --porcelain)" ]; then
    echo "The Python deployment tree has local changes. Commit or stash them before deploying." >&2
    exit 1
  fi
  for unit in $UNITS; do
    state=$(systemctl is-enabled "$unit" 2>/dev/null || true)
    case "$state" in
      masked|masked-runtime)
        echo "$unit is masked; unmask it before deploying." >&2
        exit 1
        ;;
    esac
  done

  sudo -v
  git pull --ff-only

  commit=$(git rev-parse --short HEAD)
  release_id="$(date -u +%Y%m%dT%H%M%SZ)-$commit-$$"
  release_root="$python_dir/.deploy/releases/$release_id"
  rollback_dir="$release_root/rollback"
  mkdir -p "$release_root"
  if [ "$refresh_dependencies" -eq 0 ]; then
    mkdir -p "$release_root/constraints"
    if [ -x ".venv/bin/python" ]; then
      freeze_environment ".venv" > "$release_root/constraints/.environment.txt"
    else
      : > "$release_root/constraints/.environment.txt"
    fi
  fi

  if [ "$refresh_dependencies" -eq 1 ]; then
    ./init.sh services --venv-root "$release_root"
  else
    ./init.sh services --venv-root "$release_root" --constraints-dir "$release_root/constraints"
  fi
  freeze_environment "$release_root/.venv" > "$release_root/.environment.txt"

  database_path=$("$release_root/.venv/bin/python" -c \
    'from pathlib import Path; from data_acquisition.shared.settings import database_path; print(database_path().resolve())')
  mkdir -p "$rollback_dir"
  capture_unit_state "$rollback_dir"

  maintenance_started=1
  for unit in $STOP_UNITS; do
    load_state=$(systemctl show --property=LoadState --value "$unit")
    if [ "$load_state" = "loaded" ]; then
      case "$unit" in
        *-digest.service|*-alarm.service)
          if systemctl is-active --quiet "$unit"; then
            if ! wait_for_one_shot "$unit"; then
              echo "$unit did not finish within 30 seconds; stopping it for deployment." >&2
            fi
            remove_active_state "$unit" "$rollback_dir/active"
          fi
          ;;
      esac
      sudo systemctl stop "$unit"
    fi
  done

  if [ -f "$database_path" ]; then
    database_backup="$rollback_dir/database-before.sqlite3"
    copy_database "$database_path" "$database_backup"
    database_existed=1
  fi

  unit_install_started=1
  for unit in $UNITS; do
    sed -e "s|^User=pi\$|User=$service_user|" \
        -e "s|$UNIT_TEMPLATE_DIR|$python_dir|g" \
        "../deploy/$unit" | sudo tee "/etc/systemd/system/$unit" >/dev/null
  done
  sudo mkdir -p "$TIME_WAIT_DROPIN_DIR"
  sudo cp ../deploy/systemd-time-wait-sync.service.d/timeout.conf "$TIME_WAIT_DROPIN_DIR/timeout.conf"

  environment_switch_started=1
  stable=".venv"
  if [ -L "$stable" ]; then
    printf 'symlink\n' > "$rollback_dir/environment-runtime"
    readlink "$stable" > "$rollback_dir/previous-runtime"
    rm -f "$stable"
  elif [ -d "$stable" ]; then
    printf 'directory\n' > "$rollback_dir/environment-runtime"
    mv "$stable" "$rollback_dir/previous-runtime"
  else
    printf 'absent\n' > "$rollback_dir/environment-runtime"
  fi
  ln -s "$release_root/.venv" "$stable"

  remove_obsolete_units
  sudo systemctl daemon-reload
  sudo systemctl enable "$TIME_WAIT_UNIT"
  sudo systemctl enable --now data-acquisition.service
  sudo systemctl enable --now data-acquisition-web.service
  systemctl is-active --quiet data-acquisition.service
  systemctl is-active --quiet data-acquisition-web.service
  verify_obsolete_units_inactive
  "$release_root/.venv/bin/python" - <<'PY'
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

last_error = None
for _ in range(10):
    try:
        with urlopen("http://127.0.0.1:5000/", timeout=2) as response:
            response.read()
        break
    except (URLError, TimeoutError) as error:
        last_error = error
        time.sleep(1)
else:
    print(f"Web health check failed: {last_error}", file=sys.stderr)
    sys.exit(1)
PY
  for timer in $TIMERS; do
    case " $enabled_units " in
      *" $timer "*) sudo systemctl enable --now "$timer" ;;
      *) echo "Left $timer disabled" ;;
    esac
  done
  for unit in $BOOT_UNITS; do
    case " $enabled_units " in
      *" $unit "*) sudo systemctl enable "$unit" ;;
      *) echo "Left $unit disabled" ;;
    esac
  done

  if [ -n "$database_backup" ]; then
    rm -f "$database_backup"
  fi
  rm -rf .venv-acquisition .venv-web .venv-notifications
  deployment_succeeded=1
  echo "Deployed release $release_id"
  echo "The shared runtime environment and resolved dependency snapshot are retained in $release_root"
  systemctl --no-pager status data-acquisition.service data-acquisition-web.service $TIMERS || true
}

trap 'exit 1' HUP INT TERM
trap rollback EXIT
main "$@"
