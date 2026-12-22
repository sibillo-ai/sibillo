# Reach it from other devices

How to open Sibillo from your phone and your other computers, safely.

By default the web app and the API listen only on `127.0.0.1:8080`. To reach
them from your phone, put them behind the reverse proxy you already use for
HTTPS (Caddy, Traefik, nginx), then set in `.env`, in the
installation's directory:

```bash
SIBILLO_PUBLISH=127.0.0.1:8080
SIBILLO_TRUSTED_PROXIES=172.18.0.1
```

`SIBILLO_TRUSTED_PROXIES` is the address the API sees the proxy connect from, so
that rate limits count the real client (ADR-0047). For a proxy on the same
host it is the gateway of the deployment's network:
`docker network inspect sibillo_egress --format '{{(index .IPAM.Config 0).Gateway}}'`.
Run `docker compose up --detach --wait` again after changing `.env`.

The web app needs HTTPS, or `localhost`: it signs in with a `Secure` cookie,
which browsers keep only over HTTPS (ADR-0067). Through the proxy, open the
app's address on your phone and use the browser's **Add to Home Screen** to
install it. Publishing plain HTTP on your network
(`SIBILLO_PUBLISH=0.0.0.0:8080`) leaves only the API usable, and sends passwords
and tokens unencrypted: do it only on a network you fully trust.

The proxy must also let large uploads through: a file attached to a message
can be up to 1 GB (`SIBILLO_UPLOAD_MAX_MB`), and nginx refuses anything over
1 MB unless told otherwise. In nginx, add to the app's `server` block:

```nginx
client_max_body_size 1g;
```
