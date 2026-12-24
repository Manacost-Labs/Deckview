#!/usr/bin/env bash
# Copy the api.decks.hs-manacost.ru certificate to the regional proxies.
# Installed as /usr/local/sbin/sync-decks-api-cert-to-edges: a certbot deploy
# hook, and a daily step of edge-cert-sync-all.
set -euo pipefail

domain=api.decks.hs-manacost.ru
expected_lineage=/etc/letsencrypt/live/$domain
lineage=${RENEWED_LINEAGE:-$expected_lineage}
[[ "$lineage" == "$expected_lineage" ]] || exit 0

exec 9>/run/lock/decks-api-cert-sync.lock
flock -n 9 || exit 0

openssl x509 -in "$lineage/fullchain.pem" -noout -checkend 1209600
certificate_key=$(openssl x509 -in "$lineage/fullchain.pem" -pubkey -noout | sha256sum)
private_key=$(openssl pkey -in "$lineage/privkey.pem" -pubout | sha256sum)
[[ "$certificate_key" == "$private_key" ]]
source_fingerprint=$(openssl x509 -in "$lineage/fullchain.pem" -noout -fingerprint -sha256)

failed=0
if [[ -e /etc/nginx/conf.d/deckview-api.conf ]]; then
    if ! nginx -t -q || ! systemctl reload nginx; then
        echo "certificate not loaded here" >&2
        failed=1
    fi
fi

destination=/etc/nginx/ssl/$domain
edges=(
    "root@186.246.28.244|/root/.ssh/koloda_proxy_ru-novosibirsk_ed25519"
    "debian@57.129.183.118|/home/debian/.ssh/koloda_proxy_ed25519"
)

for edge in "${edges[@]}"; do
    IFS='|' read -r target identity <<< "$edge"
    options=(-i "$identity" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes
        -o UserKnownHostsFile=/home/debian/.ssh/known_hosts -o ConnectTimeout=10)
    # The key travels inside the SSH stream and never lands in a temporary file
    # that another account could read.
    if tar -C "$lineage" -chf - fullchain.pem privkey.pem |
        ssh "${options[@]}" "$target" "sudo -n bash -c '
            set -euo pipefail
            umask 077
            destination=$destination
            new=\$(mktemp -d /etc/nginx/ssl/.decks-api.XXXXXX)
            trap \"rm -rf -- \$new\" EXIT
            tar -C \"\$new\" --no-same-owner -xf - fullchain.pem privkey.pem
            current=\$(openssl x509 -in \"\$destination/fullchain.pem\" -noout -fingerprint -sha256 2>/dev/null || true)
            # The files may be there while nginx still serves the previous ones.
            served=\$(openssl s_client -connect 127.0.0.1:443 -servername $domain </dev/null 2>/dev/null |
                openssl x509 -noout -fingerprint -sha256 2>/dev/null || true)
            if [ \"\$current\" = \"$source_fingerprint\" ]; then
                [ \"\$served\" = \"$source_fingerprint\" ] && { echo unchanged; exit 0; }
                nginx -t -q
                systemctl reload nginx
                echo reloaded
                exit 0
            fi
            install -d -o root -g root -m 0755 \"\$destination\"
            for f in fullchain.pem privkey.pem; do
                [ ! -e \"\$destination/\$f\" ] || cp -a \"\$destination/\$f\" \"\$destination/\$f.previous\"
            done
            install -o root -g root -m 0644 \"\$new/fullchain.pem\" \"\$destination/fullchain.pem\"
            install -o root -g root -m 0600 \"\$new/privkey.pem\" \"\$destination/privkey.pem\"
            if ! nginx -t -q; then
                for f in fullchain.pem privkey.pem; do
                    [ ! -e \"\$destination/\$f.previous\" ] || cp -a \"\$destination/\$f.previous\" \"\$destination/\$f\"
                done
                exit 1
            fi
            systemctl reload nginx
            echo updated
        '"; then
        echo "certificate ok: $target"
    else
        echo "certificate sync FAILED: $target" >&2
        failed=1
    fi
done
exit "$failed"
