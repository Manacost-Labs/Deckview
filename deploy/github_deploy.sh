#!/usr/bin/env bash
set -euo pipefail

revision="${1:?Usage: github_deploy.sh COMMIT_SHA}"
deploy_base="${DECKVIEW_DEPLOY_BASE:-/srv/deckview}"
repository_url="${DECKVIEW_REPOSITORY_URL:-https://github.com/Manacost-Labs/Deckview-TG.git}"
services="${DECKVIEW_DEPLOY_SERVICES:-deckview-bot deckview-web deckview-worker}"
healthcheck_url="${DECKVIEW_HEALTHCHECK_URL:-http://127.0.0.1:5000/deckview-api/v1/health}"

# Non-login deploy shells do not load rustup automatically. Prefer the pinned
# service user's stable toolchain over Debian's legacy Cargo package.
if [[ -f "$HOME/.cargo/env" ]]; then
  # shellcheck disable=SC1091
  source "$HOME/.cargo/env"
fi

if [[ ! "$revision" =~ ^[0-9a-f]{40}$ ]]; then
  echo "Deployment revision must be a full Git commit SHA." >&2
  exit 2
fi

if [[ "$deploy_base" != /* || "$deploy_base" == "/" || \
      "$deploy_base" == "/home" || "$deploy_base" =~ ^/home/[^/]+/?$ ]]; then
  echo "Unsafe DECKVIEW_DEPLOY_BASE: $deploy_base" >&2
  exit 2
fi

releases_dir="$deploy_base/releases"
shared_dir="$deploy_base/shared"
current_link="$deploy_base/current"
release_dir="$releases_dir/$revision"
previous_release=""

# The tests and the Reno rendering run before the deployment, not here. Require
# their result for this revision before creating a release or touching shared state.
results="${DECKVIEW_CHECK_RESULTS:-/home/debian/deckview-local-results}"
evidence_snapshot() {
  python3 -I - "$results" "$revision" "$1" <<'PYTHON'
import hashlib
import json
import os
import pwd
import stat
import sys
from pathlib import Path

root, sha, phase = sys.argv[1:]
anchor = Path("/")
owner = pwd.getpwnam("debian").pw_uid
identity = []


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def check(fd, owners):
    info = os.fstat(fd)
    if info.st_uid not in owners or info.st_mode & 0o022:
        raise ValueError("unsafe owner or permissions")
    identity.append((info.st_dev, info.st_ino, info.st_mode, info.st_uid,
                     info.st_ctime_ns if stat.S_ISREG(info.st_mode) else None))
    return info


def read(name, limit):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
        info = check(stream.fileno(), {owner})
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise ValueError(f"unsafe file: {name}")
        if phase == "recheck":
            return None
        data = stream.read(limit + 1)
        if len(data) != info.st_size or os.fstat(stream.fileno()).st_ctime_ns != info.st_ctime_ns:
            raise ValueError(f"changed file: {name}")
        return data


try:
    # Walk from a trusted root. Never follow a substituted parent symlink.
    parts = Path(root).relative_to(anchor).parts
    if not parts or ".." in parts:
        raise ValueError("unsafe results path")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(anchor, flags)
    for index, part in enumerate((*parts, sha)):
        child = os.open(part, flags, dir_fd=directory)
        os.close(directory)
        directory = child
        check(directory, {owner} if index >= len(parts) - 1 else {0, owner})
    raw = read("result.json", 16384)
    names = ("reno-30.png", "reno-40.png")
    if phase == "initial":
        marker = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(marker, dict) or set(marker) != {"sha", "unittest", "reno", "png_sha256"}:
            raise ValueError("invalid result schema")
        if marker["sha"] != sha or marker["unittest"] != "passed" or marker["reno"] != "passed":
            raise ValueError("wrong revision or failed tests")
        hashes = marker["png_sha256"]
        if not isinstance(hashes, dict) or set(hashes) != set(names):
            raise ValueError("expected both Reno PNG hashes")
    elif phase != "recheck":
        raise ValueError("unknown verification phase")
    for name in names:
        data = read(name, 32000000)
        if phase == "initial":
            if not data.startswith(b"\x89PNG\r\n\x1a\n") or hashlib.sha256(data).hexdigest() != hashes[name]:
                raise ValueError(f"invalid PNG or digest for {name}")
    # Reopen by descriptor and compare inode and change time without rereading
    # or reparsing a potentially replaced marker.
    print(hashlib.sha256(repr(identity).encode()).hexdigest())
except (OSError, ValueError) as exc:
    sys.exit(f"Missing or invalid check results for {sha}: {exc}")
PYTHON
}

snapshot=$(evidence_snapshot initial)
exec 9>"$deploy_base/.deploy.lock"
flock -n 9 || { echo "Deployment already running" >&2; exit 3; }
if [[ ! -L "$current_link" || ! -d "$current_link" || ! -f "$shared_dir/.env" ]]; then
  echo "Bootstrap a working previous release and shared environment first" >&2
  exit 3
fi
previous_release="$(readlink -e "$current_link")"
if [[ -L "$release_dir" || "$release_dir" -ef "$previous_release" ]]; then
  echo "Refusing to rebuild active or symlinked release" >&2
  exit 4
fi
mkdir -p "$releases_dir"

if [[ ! -d "$release_dir/.git" ]]; then
  if [[ -e "$release_dir" ]]; then
    echo "Release path already exists but is not a Git checkout: $release_dir" >&2
    exit 4
  fi
  git clone --quiet --filter=blob:none "$repository_url" "$release_dir"
fi
git -C "$release_dir" fetch --quiet origin "$revision"
git -C "$release_dir" checkout --quiet --detach "$revision"

link_shared_directory() {
  local relative_path="$1"
  local packaged_path="$release_dir/$relative_path"
  local shared_path="$shared_dir/$relative_path"
  mkdir -p "$(dirname "$packaged_path")" "$shared_path"
  if [[ -d "$packaged_path" && ! -L "$packaged_path" ]]; then
    if [[ -f "$packaged_path/.gitkeep" ]] && \
       [[ "$(find "$packaged_path" -mindepth 1 -maxdepth 1 | wc -l)" -eq 1 ]]; then
      mv "$packaged_path" "$packaged_path.repository-placeholder"
    else
      rmdir "$packaged_path" 2>/dev/null || {
        echo "Refusing to replace non-empty packaged directory: $packaged_path" >&2
        exit 5
      }
    fi
  fi
  ln -sfn "$shared_path" "$packaged_path"
}

ln -sfn "$shared_dir/.env" "$release_dir/.env"
for relative_path in cache cards library tmp_decks static/generated user_assets/backgrounds user_assets/logos; do
  link_shared_directory "$relative_path"
done
mkdir -p "$shared_dir/db"
touch "$shared_dir/db/cards_local.db"
ln -sfn "$shared_dir/db/cards_local.db" "$release_dir/db/cards_local.db"

python3 -m venv "$release_dir/.venv"
"$release_dir/.venv/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip
"$release_dir/.venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$release_dir/requirements.txt"
"$release_dir/.venv/bin/python" -m pip install --quiet --disable-pip-version-check maturin==1.14.1

mkdir -p "$release_dir/native-wheels"
(
  cd "$release_dir/rust/deckview_core"
  "$release_dir/.venv/bin/maturin" build \
    --release \
    --locked \
    --interpreter "$release_dir/.venv/bin/python" \
    --out "$release_dir/native-wheels"
)
"$release_dir/.venv/bin/python" -m pip install \
  --quiet \
  --disable-pip-version-check \
  --force-reinstall \
  "$release_dir"/native-wheels/deckview_core-*.whl

read -r -a units <<< "$services"
if (( ${#units[@]} != 3 )); then
  echo "Expected bot, web and worker units" >&2
  exit 4
fi

restart_services() {
  sudo systemctl restart "${units[@]}"
}

verify_release() {
  local attempt unit healthy
  for attempt in 1 2 3 4 5; do
    healthy=1
    for unit in "${units[@]}"; do
      systemctl is-active --quiet "$unit" || healthy=0
    done
    curl --fail --silent --show-error --max-time 5 "$healthcheck_url" >/dev/null || healthy=0
    if (( healthy )); then return 0; fi
    sleep 2
  done
  return 1
}

success=0
finish() {
  local status=$? failed=0
  trap - EXIT
  trap '' HUP TERM INT
  if [[ -L "$next_link" && "$next_link" -ef "$release_dir" ]]; then
    unlink "$next_link" || echo "Could not remove staging link" >&2
  fi
  if (( ! success )) && [[ "$current_link" -ef "$release_dir" ]]; then
    local back="$deploy_base/.rollback-$$"
    if ! ln -s "$previous_release" "$back" || ! mv -Tf "$back" "$current_link"; then
      echo "Could not restore current" >&2
      exit 7
    fi
    restart_services || failed=1
    verify_release || failed=1
    if (( failed )); then
      echo "Rollback failed verification; check services immediately" >&2
      exit 7
    fi
    echo "Rollback verified: $previous_release" >&2
  fi
  exit "$status"
}

next_link="$deploy_base/.current-$$"
ln -s "$release_dir" "$next_link"
trap finish EXIT
trap 'exit 129' HUP
trap 'exit 143' TERM
trap 'exit 130' INT
if [[ "$snapshot" != "$(evidence_snapshot recheck)" || ! "$current_link" -ef "$previous_release" ]]; then
  echo "Evidence or current changed during build" >&2
  exit 5
fi
mv -Tf "$next_link" "$current_link"
if ! restart_services; then
  echo "Service restart failed" >&2
  exit 6
fi
if ! verify_release; then
  echo "Health check failed for $revision" >&2
  exit 6
fi
success=1
echo "Deployed and verified $revision"
