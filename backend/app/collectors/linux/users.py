from app.collectors.base import Collector
from app.domain.inventory import CollectionStatus, RawInventory, UserAccount


class LinuxUsersCollector(Collector):
    name = "linux.users"

    _COMMAND = r"""
emit_users() {
    cut -d : -f 1,3,4,7 | sed "s/^/$1:/"
}

test -r /etc/passwd || exit 1
emit_users local < /etc/passwd

# NSS can also expose machine-local accounts via providers such as systemd.
# Query only the configured directory providers for domain accounts.
providers=$(awk '
    /^[[:space:]]*passwd[[:space:]]*:/ {
        sub(/^[[:space:]]*passwd[[:space:]]*:[[:space:]]*/, "")
        sub(/#.*/, "")
        gsub(/\[[^]]*\]/, "")
        for (i = 1; i <= NF; i++)
            if ($i ~ /^(sss|winbind|ldap|nis|nisplus|vas4|centrifydc)$/) print $i
    }
' /etc/nsswitch.conf 2>/dev/null)
if [ -n "$providers" ]; then
    # SSSD and winbind may resolve named accounts with enumeration disabled.
    names=$({ who 2>/dev/null | awk '{ print $1 }'; id -un; } | sort -u)
    for provider in $providers; do
        if entries=$(getent -s "$provider" passwd); then
            printf '%s\n' "$entries" | sed '/^$/d' | emit_users domain
        else
            printf '%s\n' partial
        fi
        printf '%s\n' "$names" | while IFS= read -r name; do
            [ -n "$name" ] || continue
            getent -s "$provider" -- passwd "$name" | emit_users domain
        done
    done
fi
"""

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        output = await connection.run(self._COMMAND)
        partial = False
        users = {}
        local_accounts = set()
        for line in filter(str.strip, output.splitlines()):
            if line == "partial":
                partial = True
                continue
            try:
                account_type, name, uid, gid, shell = line.split(":", 4)
                user = UserAccount(account_type=account_type, name=name, uid=int(uid), gid=int(gid), shell=shell or None)
            except ValueError:
                partial = True
                continue
            if account_type == "local":
                local_accounts.add((user.name, user.uid))
            elif (user.name, user.uid) in local_accounts:
                continue
            users.setdefault(user.identity(), user)

        inventory.users.extend(users.values())
        if partial:
            return CollectionStatus.PARTIAL
        return CollectionStatus.SUCCESS if users else CollectionStatus.EMPTY
