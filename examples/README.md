# Examples

| Example | When to use it |
|---|---|
| [`docker-run.sh`](docker-run.sh) | One command, no compose file |
| [`caddy/`](caddy/) | HTTPS with automatic certificates — the simplest way to use TunerDeck away from home |
| [`nginx/`](nginx/) | You already run nginx |
| [`traefik/`](traefik/) | You already run Traefik with Docker labels |
| [`../docker-compose.demo.yml`](../docker-compose.demo.yml) | Try it with a fake tuner, no hardware needed |
| [`../deploy/kubernetes/`](../deploy/kubernetes/) | Kubernetes (kustomize) |

Whatever proxy you use, the only thing TunerDeck needs is **response buffering
off** for `/api/streams/` so video segments arrive promptly. No WebSocket
configuration is required. Set `COOKIE_SECURE=true` once you serve it over HTTPS, and `TRUSTED_PROXIES` to the proxy's address
or network so TunerDeck sees real client IPs (login throttling); leave it unset to ignore `X-Forwarded-For`.
