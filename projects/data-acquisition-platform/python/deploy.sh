#!/bin/sh
# Stages a shared runtime environment, then switches systemd to it with rollback on failure.
set -eu

TIMERS="weather-digest.timer weather-alarm.timer"
BOOT_UNITS="weather-boot.service"
UNITS="weather-acquisition.service weather-web.service weather-digest.service weather-alarm.service $TIMERS $BOOT_UNITS"
LEGACY_ACQUISITION_UNIT=weather-sensors.service
STOP_UNITS="$TIMERS weather-digest.service weather-alarm.service weather-web.service weather-acquisition.service $LEGACY_ACQUISITION_UNIT"
TIME_WAIT_UNIT=systemd-time-wait-sync.service
TIME_WAIT_DROPIN_DIR=/etc/systemd/system/systemd-time-wait-sync.service.d
UNIT_TEMPLATE_DIR=/home/pi/embedded/projects/data-acquisition-platform/python
LEGACY_PROJECT_PATH=projects/weather-station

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

migrate_legacy_file() {
  source_file=$1
  destination_file=$2
  [ -f "$source_file" ] || return 0
  if [ -e "$destination_file" ]; then
    if ! cmp -s "$source_file" "$destination_file"; then
      echo "Both legacy and new state files exist and differ: $source_file and $destination_file" >&2
      echo "Resolve the conflict manually; deployment will not overwrite either file." >&2
      return 1
    fi
    return 0
  fi
  mkdir -p "$(dirname "$destination_file")"
  cp -p "$source_file" "$destination_file"
  echo "Copied legacy configuration to $destination_file"
}

migrate_legacy_database() {
  legacy_python_dir=$1
  destination_database=$2
  [ -d "$legacy_python_dir" ] || return 0
  source_database=$(python3 - "$legacy_python_dir/config.json" <<'PY'
import json
import sys
from pathlib import Path

config_path = Path(sys.argv[1])
config = json.loads(config_path.read_text()) if config_path.is_file() else {}
relative_path = config.get("storage", {}).get("database_path", "instance/weather.sqlite3")
database = Path(relative_path)
print((database if database.is_absolute() else config_path.parent / database).resolve())
PY
)
  [ -f "$source_database" ] || return 0
  [ "$source_database" = "$destination_database" ] && return 0
  if [ -e "$destination_database" ]; then
    if python3 - "$source_database" "$destination_database" <<'PY'
import itertools
import sqlite3
import sys

source = sqlite3.connect(sys.argv[1])
destination = sqlite3.connect(sys.argv[2])
try:
    same = all(
        left == right
        for left, right in itertools.zip_longest(source.iterdump(), destination.iterdump())
    )
finally:
    destination.close()
    source.close()
sys.exit(0 if same else 1)
PY
    then
      return 0
    fi
    echo "Both legacy and new databases exist with different contents: $source_database and $destination_database" >&2
    echo "Deployment will not merge or overwrite either database; resolve the conflict manually." >&2
    return 1
  fi
  mkdir -p "$(dirname "$destination_database")"
  copy_database "$source_database" "$destination_database"
  echo "Copied legacy SQLite data to $destination_database; the original database remains untouched."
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
  for unit in $UNITS $LEGACY_ACQUISITION_UNIT $TIME_WAIT_UNIT; do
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
  for unit in $UNITS $LEGACY_ACQUISITION_UNIT; do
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

restore_environment_links() {
  state_dir=$1
  for environment in runtime acquisition web notifications; do
    if [ "$environment" = "runtime" ]; then
      stable=".venv"
    else
      stable=".venv-$environment"
    fi
    previous="$state_dir/previous-$environment"
    kind_file="$state_dir/environment-$environment"
    [ -f "$kind_file" ] || continue
    if [ -L "$stable" ]; then
      rm -f "$stable"
    elif [ -e "$stable" ]; then
      if [ -d "$stable" ]; then
        rmdir "$stable" 2>/dev/null || true
      fi
    fi
    kind=$(cat "$kind_file")
    case "$kind" in
      symlink) ln -s "$(cat "$previous")" "$stable" ;;
      directory) mv "$previous" "$stable" ;;
      absent) ;;
    esac
  done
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
    restore_environment_links "$rollback_dir"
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
  repo_root=$(git rev-parse --show-toplevel)
  legacy_python_dir="$repo_root/$LEGACY_PROJECT_PATH/python"
  state_migration_marker="$python_dir/.deploy/project-path-migrated"
  state_migration_pending=0

  if [ "$(id -u)" -eq 0 ]; then
    echo "Run as the service user, not root." >&2
    exit 1
  fi
  if ! command -v systemctl >/dev/null 2>&1; then
    echo "systemctl not found. deploy.sh runs on the Pi only." >&2
    exit 1
  fi
  if [ -n "$(git -C "$repo_root" status --porcelain)" ]; then
    echo "The repository has local changes. Commit or stash them before deploying." >&2
    exit 1
  fi
  if [ ! -f "$state_migration_marker" ] && [ "$legacy_python_dir" != "$python_dir" ] && [ -d "$legacy_python_dir" ]; then
    state_migration_pending=1
    migrate_legacy_file "$legacy_python_dir/.env" "$python_dir/.env"
    migrate_legacy_file "$legacy_python_dir/config.json" "$python_dir/config.json"
  fi
  for unit in $UNITS $LEGACY_ACQUISITION_UNIT; do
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
    if [ -L ".venv" ] && [ -x ".venv/bin/python" ]; then
      freeze_environment ".venv" > "$release_root/constraints/.environment.txt"
    else
      : > "$release_root/constraints/.environment.txt"
      for service in acquisition web notifications; do
        if [ -x ".venv-$service/bin/python" ]; then
          freeze_environment ".venv-$service" >> "$release_root/constraints/.environment.txt"
        fi
      done
      if [ -s "$release_root/constraints/.environment.txt" ]; then
        echo "Staging the shared environment using the installed service versions as constraints."
      fi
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
        weather-digest.service|weather-alarm.service)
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

  if [ "$state_migration_pending" -eq 1 ]; then
    migrate_legacy_database "$legacy_python_dir" "$database_path"
  fi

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
  for environment in runtime acquisition web notifications; do
    if [ "$environment" = "runtime" ]; then
      stable=".venv"
    else
      stable=".venv-$environment"
    fi
    previous="$rollback_dir/previous-$environment"
    if [ -L "$stable" ]; then
      printf 'symlink\n' > "$rollback_dir/environment-$environment"
      readlink "$stable" > "$previous"
      rm -f "$stable"
    elif [ -d "$stable" ]; then
      printf 'directory\n' > "$rollback_dir/environment-$environment"
      mv "$stable" "$previous"
    else
      printf 'absent\n' > "$rollback_dir/environment-$environment"
    fi
    if [ "$environment" = "runtime" ]; then
      ln -s "$release_root/.venv" "$stable"
    fi
  done

  legacy_load_state=$(systemctl show --property=LoadState --value "$LEGACY_ACQUISITION_UNIT")
  if [ "$legacy_load_state" = "loaded" ]; then
    sudo systemctl disable "$LEGACY_ACQUISITION_UNIT"
  fi
  sudo systemctl daemon-reload
  sudo systemctl enable "$TIME_WAIT_UNIT"
  sudo systemctl enable --now weather-acquisition.service
  sudo systemctl enable --now weather-web.service
  systemctl is-active --quiet weather-acquisition.service
  systemctl is-active --quiet weather-web.service
  "$release_root/.venv/bin/python" - <<'PY'
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

last_error = None
for _ in range(10):
    try:
        with urlopen("http://127.0.0.1:5000/health", timeout=2) as response:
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

  if [ "$legacy_load_state" = "loaded" ]; then
    sudo rm -f "/etc/systemd/system/$LEGACY_ACQUISITION_UNIT"
    sudo systemctl daemon-reload
  fi
  if [ -n "$database_backup" ]; then
    rm -f "$database_backup"
  fi
  deployment_succeeded=1
  if [ "$state_migration_pending" -eq 1 ]; then
    mkdir -p "$(dirname "$state_migration_marker")"
    printf 'migrated\n' > "$state_migration_marker"
  fi
  echo "Deployed release $release_id"
  echo "The shared runtime environment and resolved dependency snapshot are retained in $release_root"
  systemctl --no-pager status weather-acquisition.service weather-web.service $TIMERS || true
}

trap 'exit 1' HUP INT TERM
trap rollback EXIT
main "$@"
