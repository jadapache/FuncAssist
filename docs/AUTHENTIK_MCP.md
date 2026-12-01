# authentik como proveedor de identidad del endpoint MCP

FuncAssist solo **valida** los tokens (servidor de recursos). authentik ejecuta OAuth 2.1 con PKCE, el consentimiento, los tokens de vida corta y el refresco. Despliegue basado en la [guía oficial de Docker Compose](https://docs.goauthentik.io/install-config/install/docker-compose/) (sin Redis, que ya no hace falta; sin el socket de Docker en el worker).

Contexto del diseño: [SECURITY_MCP_EXTERNAL_AGENTS.md](./SECURITY_MCP_EXTERNAL_AGENTS.md).

## Piezas

| Archivo | Para qué |
|---|---|
| `compose.yaml` (perfil `authentik`) | authentik (servidor, worker, PostgreSQL propio) y un nginx que le pone TLS. Los servicios solo arrancan con el perfil `authentik`; el backend recibe las variables `MCP_OAUTH_*`, vacías (endpoint apagado) mientras no se define `AUTHENTIK_PUBLIC_URL`. |
| `docker/authentik/blueprints/funcassist-mcp.yaml` | Crea el proveedor OAuth2 público `funcassist-mcp`, la aplicación y los mapeos de alcance. |
| `docker/authentik/proxy.conf` | TLS delante de authentik con el certificado de `TLS_CERT_DIR`. |
| `docker/nginx/server-common.conf` | Publica `/mcp` y `/.well-known/oauth-protected-resource` del backend. |

## Puesta en marcha

1. DNS interno para authentik (por ejemplo `idp.miempresa.local`) y un certificado cuyo SAN cubra ese nombre y el de FuncAssist (`certs/tls.crt` y `tls.key`, ver [DEPLOY_HTTPS.md](./DEPLOY_HTTPS.md)). authentik debe estar en HTTPS: FuncAssist deja el endpoint apagado si el emisor o el JWKS no lo son.
2. En `.env`:
   ```
   AUTHENTIK_HOST=idp.miempresa.local
   AUTHENTIK_PORT=9443
   AUTHENTIK_PUBLIC_URL=https://idp.miempresa.local:9443
   AUTHENTIK_PG_PASS=<openssl rand -base64 36 | tr -d '\n'>
   AUTHENTIK_SECRET_KEY=<openssl rand -base64 60 | tr -d '\n'>
   FRONTEND_URL=https://funcassist.miempresa.local:6728
   ```
3. `docker compose --profile authentik up -d` (o `COMPOSE_PROFILES=authentik` en `.env`). Sin el perfil, `docker compose up -d` no toca authentik. Los valores de `AUTHENTIK_PG_PASS` y `AUTHENTIK_SECRET_KEY` no pueden quedar vacíos cuando se usa el perfil.
4. Abre `AUTHENTIK_PUBLIC_URL` + `/if/flow/initial-setup/` y fija la contraseña de `akadmin`.
5. En FuncAssist (Perfil → MCP) activa el interruptor del endpoint y registra cada cliente con su **identificador OAuth** (el `client_id` del proveedor en authentik) y su techo de clasificación.

Si el certificado es de una CA corporativa que el contenedor del backend no conoce, el backend no podrá leer el JWKS: añade esa CA a la imagen o al almacén de confianza del contenedor.

## Qué configura el blueprint

- Proveedor **público** (sin secreto), PKCE, consentimiento explícito, token de acceso de **10 minutos** (FuncAssist rechaza más de 15), refresco de 30 días, firma RS256 con la clave autofirmada de authentik.
- Emisor: `<AUTHENTIK_PUBLIC_URL>/application/o/funcassist-mcp/`. JWKS: `.../jwks/`.
- Redirecciones: solo bucle local (`http://localhost:<puerto>/...`, RFC 8252). Añade en el panel de authentik las URI https de cada agente. Proveedor y aplicación se crean una vez (`state: created`), así que esos cambios no se pisan al reiniciar.
- **Audiencia.** authentik fija siempre `aud` = `client_id`, no la URL del endpoint. Los tres mapeos de alcance (`knowledge:read`, `documents:read`, `integrations:read`) añaden la claim `mcp_resource` (URL del endpoint) y `preferred_username`; el backend usa `MCP_OAUTH_AUDIENCE_CLAIM=mcp_resource` y exige que contenga su URL. Un token de otra aplicación de authentik no lleva esa claim y se rechaza.

## Un proveedor por agente

`azp` (cliente) es el `client_id` del proveedor, y de ahí sale el techo de clasificación por cliente. Si todos los agentes comparten el proveedor `funcassist-mcp`, comparten también techo. Para techos distintos, duplica el proveedor y la aplicación en authentik con otro `client_id`, enlaza los mismos mapeos de alcance y registra ese `client_id` en FuncAssist.

## Usuarios

El usuario del token es `preferred_username` de authentik y debe coincidir con el nombre de usuario de FuncAssist. Si no existe o no está aprobado, el acceso se deniega.

## Verificado y no verificado

Verificado con authentik 2026.8.7 en una instancia desechable por HTTP: el blueprint se aplica sin errores, el descubrimiento OIDC anuncia el emisor, el JWKS y los tres alcances, y un token real (RS256, 10 minutos) lo valida el código de FuncAssist con usuario, cliente y alcances correctos; una URL de endpoint distinta se rechaza.

No verificado: el flujo interactivo completo con PKCE y consentimiento desde un agente real, el TLS con `authentik-proxy` y el certificado propio, el nginx de `server-common.conf` y la compatibilidad de cada cliente (Claude, Gemini, Kiro...). Authentik tampoco anuncia RFC 8414 ni RFC 8707; los clientes que los exijan pueden no conectar.
