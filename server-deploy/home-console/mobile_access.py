"""Migrate the private home to standard HTTPS, preserving the existing login.

Run as root. Keeps the old Harness entry; redirects old /home URLs to port 443.
Never exposes a backend listener or changes QQ/account settings.
"""
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
import subprocess


def prepare(caddy, unit, page):
    match = re.search(r'https://([\d.]+):13600\s*\{', caddy)
    if not match:
        raise ValueError('Existing HTTPS IP origin not found')
    host = match[1]
    origin = 'https://' + host
    if '# Bigfish standard HTTPS home' not in caddy:
        old = '''\thandle /home {
\t\treverse_proxy 127.0.0.1:13220
\t}
\thandle /home/* {
\t\treverse_proxy 127.0.0.1:13220
\t}'''
        if caddy.count(old) != 1:
            raise ValueError('Unexpected existing home routes')
        new = f'''\thandle /home {{
\t\tredir {origin}{{uri}} 308
\t}}
\thandle /home/* {{
\t\tredir {origin}{{uri}} 308
\t}}'''
        caddy = caddy.replace(old, new, 1)
        caddy += f'''
# Bigfish standard HTTPS home — same administrator authentication.
{origin} {{
    tls {{
        issuer acme {{
            profile shortlived
            disable_tlsalpn_challenge
        }}
    }}
    @home path /home /home/*
    handle @home {{
        reverse_proxy 127.0.0.1:13220
    }}
    @auth path /auth /auth/*
    handle @auth {{
        reverse_proxy 127.0.0.1:8080 {{
            header_up Host 127.0.0.1:8080
            header_up X-Forwarded-Host {{http.request.hostport}}
            header_up X-Forwarded-Proto https
            header_up X-Real-IP {{http.request.remote.host}}
        }}
    }}
    handle / {{
        redir /home/ 302
    }}
    handle {{
        respond "Not Found" 404
    }}
}}
'''
    updated, count = re.subn(r'Environment=HOME_ORIGIN=https://[^\s]+', 'Environment=HOME_ORIGIN='+origin, unit)
    if count != 1:
        raise ValueError('Unexpected home origin service configuration')
    return caddy, updated, page.replace('https://'+host+':13600/home/', origin+'/home/'), origin


def main():
    config = Path('/etc/caddy/Caddyfile')
    service = Path('/etc/systemd/system/bigfish-home.service')
    page = Path('/srv/personal-page/index.html')
    old = {path:path.read_text() for path in (config, service, page)}
    caddy, unit, html, origin = prepare(old[config], old[service], old[page])
    backup = Path('/home/ubuntu/home-console/deploy-backups') / ('mobile-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    backup.mkdir(parents=True, mode=0o700)
    for path in old:
        shutil.copy2(path, backup/path.name)
    candidate = backup/'Caddyfile.candidate'
    candidate.write_text(caddy)
    subprocess.run(['caddy','validate','--config',str(candidate),'--adapter','caddyfile'], check=True, capture_output=True)
    try:
        config.write_text(caddy)
        service.write_text(unit)
        page.write_text(html)
        subprocess.run(['systemctl','daemon-reload'], check=True)
        subprocess.run(['systemctl','restart','bigfish-home','caddy'], check=True)
        subprocess.run(['systemctl','is-active','bigfish-home','caddy','deepseek-harness'], check=True)
    except BaseException:
        for path, text in old.items():
            path.write_text(text)
        subprocess.run(['systemctl','daemon-reload'])
        subprocess.run(['systemctl','restart','bigfish-home','caddy'])
        raise
    print('Standard HTTPS home:',origin+'/home/')
    print('Configuration backup:',backup)


if __name__ == '__main__':
    main()
