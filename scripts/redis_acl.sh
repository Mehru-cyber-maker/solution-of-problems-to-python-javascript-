#!/bin/sh
# Redis ACL users for DroneNet Sentinel (NFR-18, ADR-0008).
#
# Writes an ACL file with one user per service, from passwords in the environment, then (when given
# a command) starts it with that file:
#
#   docker compose: entrypoint ["/bin/sh", "/sentinel/redis_acl.sh"], command ["redis-server", ...]
#   tests:          REDIS_ACL_FILE=/tmp/x.acl sh scripts/redis_acl.sh   (writes the file and exits)
#
# Who may do what (Redis 7 selectors: a command runs only if one selector allows the command AND
# the keys it touches; %R~ = read-only keys):
#
#   default   off: no unauthenticated access
#   admin     everything (operators, healthcheck)
#   sensor    XADD mav:messages (the only writer)   | XREAD mav:control (enforces blocks)
#   ml        consumer group on mav:messages (no XADD) | XADD mav:alerts | read mav:settings,
#             and read mav:labels / mav:messages for the dataset builder
#   backend   consumer groups on mav:messages, mav:alerts, agent:steps | XADD mav:control,
#             mav:settings, agent:steps (the only writer of the first two) | read every stream
#   attacks   XADD mav:labels only
#
# The file holds SHA-256 hashes, never the passwords. Passwords must be 16+ URL-safe characters
# (A-Z a-z 0-9 . _ ~ -, so they fit in redis://user:password@host URLs unescaped), not a
# CHANGE_ME placeholder, and all different. Generate one with:  openssl rand -hex 24
set -eu

ACL_FILE="${REDIS_ACL_FILE:-/tmp/sentinel-users.acl}"
USERS="admin sensor ml backend attacks"

fail() {
    echo "redis_acl: $*" >&2
    exit 2
}

password_of() {
    var="REDIS_$(echo "$1" | tr '[:lower:]' '[:upper:]')_PASSWORD"
    eval "pw=\${$var:-}"
    [ -n "$pw" ] || fail "$var is not set"
    case "$pw" in
        *CHANGE_ME*) fail "$var is still a CHANGE_ME placeholder" ;;
        *[!A-Za-z0-9._~-]*) fail "$var may only contain A-Z a-z 0-9 . _ ~ -" ;;
    esac
    [ "${#pw}" -ge 16 ] || fail "$var must be at least 16 characters"
    printf '%s' "$pw"
}

hash_of() {
    printf '%s' "$(password_of "$1")" | sha256sum | cut -d' ' -f1
}

# Validate everything first: a half-written file must never be served.
for u in $USERS; do password_of "$u" >/dev/null; done
dupes=$(for u in $USERS; do password_of "$u"; echo; done | sort | uniq -d)
[ -z "$dupes" ] || fail "every service needs its own password (two REDIS_*_PASSWORD values are equal)"

GROUP="+xreadgroup +xack +xgroup|create +xpending +xinfo|groups"
READ="+xread +xrange +xrevrange +xlen +exists +xinfo|stream"

umask 077
tmp="$ACL_FILE.tmp.$$"
cat >"$tmp" <<EOF
user default off resetkeys resetchannels -@all
user admin on #$(hash_of admin) ~* &* +@all
user sensor on #$(hash_of sensor) resetkeys resetchannels -@all +ping (~mav:messages +xadd) (%R~mav:control $READ)
user ml on #$(hash_of ml) resetkeys resetchannels -@all +ping (~mav:messages $GROUP) (~mav:alerts +xadd) (%R~mav:settings %R~mav:labels %R~mav:messages $READ)
user backend on #$(hash_of backend) resetkeys resetchannels -@all +ping (~mav:messages ~mav:alerts ~agent:steps $GROUP) (~mav:control ~mav:settings ~agent:steps +xadd) (%R~mav:* %R~agent:* $READ)
user attacks on #$(hash_of attacks) resetkeys resetchannels -@all +ping (~mav:labels +xadd)
EOF
mv "$tmp" "$ACL_FILE"
# The official image drops to the redis user before starting the server.
if [ "$(id -u)" = 0 ] && id redis >/dev/null 2>&1; then chown redis "$ACL_FILE"; fi
echo "redis_acl: wrote $(echo "$USERS" | wc -w | tr -d ' ') users to $ACL_FILE" >&2

[ "$#" -gt 0 ] || exit 0
if command -v docker-entrypoint.sh >/dev/null 2>&1; then
    exec docker-entrypoint.sh "$@" --aclfile "$ACL_FILE"
fi
exec "$@" --aclfile "$ACL_FILE"
