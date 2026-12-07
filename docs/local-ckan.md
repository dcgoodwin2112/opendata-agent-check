# A local CKAN to run the tool against

Stock CKAN's `robots.txt` disallows `/api/` to every agent, so a public CKAN that keeps the default cannot be used to exercise the adapter. This sets one up on loopback. It pulls images from Docker Hub and clones the CKAN project's compose files.

```bash
git clone --depth 1 https://github.com/ckan/ckan-docker.git && cd ckan-docker
cp .env.example .env
# Bind to loopback only: in docker-compose.yml, change "0.0.0.0:${NGINX_SSLPORT_HOST}" to "127.0.0.1:${NGINX_SSLPORT_HOST}"
docker compose -p oac-ckan up -d --build
```

1. **Certificate.** The shipped certificate has no subject alternative name, which Python rejects. Make one and load it:

   ```bash
   openssl req -x509 -newkey rsa:2048 -nodes -days 30 -keyout ckan-san.key -out ckan-san.crt \
     -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
   docker cp ckan-san.crt oac-ckan-nginx-1:/etc/nginx/certs/ckan-local.crt
   docker cp ckan-san.key oac-ckan-nginx-1:/etc/nginx/certs/ckan-local.key
   docker exec oac-ckan-nginx-1 nginx -s reload
   ```

2. **Test data.** A token for the fixture's test admin, then the seed script (four public datasets, one private):

   ```bash
   docker exec oac-ckan-ckan-1 ckan user token add ckan_admin oac | tail -1 | tr -d '[:space:]' > ckan-token
   python3 tools/ckan_seed.py ckan-token
   ```

3. **robots.txt.** As shipped, the run stops at the platform probe (`access.robots-api: fail`). To exercise the rest, give this tool a group, as a portal operator would, and restart:

   ```bash
   docker exec -u root oac-ckan-ckan-1 sh -c "printf '\nUser-agent: opendata-agent-check\nDisallow: /dataset/rate/\nAllow: /\n' >> /srv/app/src/ckan/ckan/templates/home/robots.txt"
   docker restart oac-ckan-ckan-1
   ```

4. **Run.**

   ```bash
   opendata-agent-check check https://localhost:8443/ --allow-private --ca-file ckan-san.crt --out results
   ```

Remove it with `docker compose -p oac-ckan down -v`.

Checked on 6 December 2026 against CKAN 2.11.7 (what the compose files built that day; they are not pinned here).
