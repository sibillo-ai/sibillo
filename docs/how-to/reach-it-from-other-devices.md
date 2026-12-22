# Reach it from other devices

How to open Sibillo from your phone and your other computers, safely.

By default the web app and the API listen only on `127.0.0.1:8080`. To reach
them from your phone, put them behind the reverse proxy you already use for
HTTPS (Caddy, Traefik, nginx), then set in `.env`, in the
installation's directory:

```bash
SIBILLO_PUBLISH=127.0.0.1:8080
SIBILLO_TRUSTED_PROXIES=172.16.0.0/12
SIBILLO_PUBLIC_ORIGIN=https://sibillo.example.org
```

`SIBILLO_PUBLIC_ORIGIN` is the address people open, without a final slash:
passkeys and [your own machines](your-own-machines.md) need it.

`SIBILLO_TRUSTED_PROXIES` is where the API sees the proxy connect from, so
that rate limits count the real client (ADR-0047). For a proxy on the same
host it is the gateway of the deployment's network, which Docker takes from
`172.16.0.0/12` and may change when it creates the network again, as after
`docker compose down`. The range above goes on working then, and only
programs of this host can use it, as long as Sibillo listens on `127.0.0.1`.
If your devices have addresses in that range themselves, or Docker was set
up with another one, give the gateway instead, and look at it again after a
`docker compose down`:
`docker network inspect sibillo_egress --format '{{(index .IPAM.Config 0).Gateway}}'`.
Run `docker compose up --detach --wait` again after changing `.env`.

The web app needs HTTPS, or `localhost`: it signs in with a `Secure` cookie,
which browsers keep only over HTTPS (ADR-0067). Through the proxy, open the
app's address on your phone and use the browser's **Add to Home Screen** to
install it. Publishing plain HTTP on your network
(`SIBILLO_PUBLISH=0.0.0.0:8080`) leaves only the API usable, and sends passwords
and tokens unencrypted: do it only on a network you fully trust.

## What the proxy must do

- **Pass the client's address** in `X-Forwarded-For`. Without it, everyone
  seems to connect from the proxy, and shares one limit of sign-in attempts.
- **Pass WebSockets**, which your own machines connect with.
- **Let large uploads through**: a file attached to a message can be up to
  1 GB (`SIBILLO_UPLOAD_MAX_MB`).

Caddy does all of this with two lines, and gets the certificate too:

```caddyfile
sibillo.example.org {
  reverse_proxy 127.0.0.1:8080
}
```

nginx has to be told. In its `http` block, for example in a file of
`/etc/nginx/conf.d/`:

```nginx
map $http_upgrade $connection_upgrade {
  default upgrade;
  ''      close;
}

server {
  listen 443 ssl;
  server_name sibillo.example.org;
  ssl_certificate     /etc/ssl/sibillo.pem;
  ssl_certificate_key /etc/ssl/sibillo.key;

  client_max_body_size 1g;

  location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $connection_upgrade;
  }
}
```
