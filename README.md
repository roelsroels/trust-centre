# Trust Centre — Self-hosted compliance document portal

[![Latest release](https://img.shields.io/github/v/release/roelsroels/trust-centre?label=release)](https://github.com/roelsroels/trust-centre/releases/latest)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)
[![Deploy with Docker Compose](https://img.shields.io/badge/deploy-Docker%20Compose-2496ED?logo=docker&logoColor=white)](#run-behind-a-reverse-proxy)
[![Container runtime: Python 3.13](https://img.shields.io/badge/container%20runtime-Python%203.13-3776AB?logo=python&logoColor=white)](Dockerfile)
[![Container security](https://github.com/roelsroels/trust-centre/actions/workflows/container-security.yml/badge.svg?branch=main)](https://github.com/roelsroels/trust-centre/actions/workflows/container-security.yml)

Publish compliance reports, certificates, and policies in a branded, self-hosted portal. Customers can browse the public library, request an account or a higher access tier, and subscribe to document updates. Manage documents, versions, agreements, customers, and branding from the same site. The app uses Flask, SQLite, private PDF storage, and SMTP.

[View screenshots](#screenshots) · [Document chat](#optional-document-chat) · [Changelog](CHANGELOG.md)

## Run behind a reverse proxy

You need Git, Docker Engine with Compose, an HTTPS hostname, and an SMTP service reachable from the containers.

```sh
git clone https://github.com/roelsroels/trust-centre.git
cd trust-centre
```

1. Copy `.env.example` to `.env` and run `chmod 600 .env`. Generate a secret with `openssl rand -hex 48` and set `SECRET_KEY`. Set `BASE_URL` to your HTTPS origin, with no path. Set `PORTAL_PORT` if port 8000 is already in use.
2. Configure `SMTP_HOST`, `SMTP_PORT`, and `FROM_EMAIL`, plus `SMTP_USER` and `SMTP_PASSWORD` if your server requires authentication. If your SMTP relay allows unauthenticated connections from an allowlisted source IP address or CIDR range, leave both credentials blank and allowlist the source address or range the relay sees for the portal containers. For submission on port 587, use `SMTP_TLS=1` and `SMTP_SSL=0`. If SMTP runs on the Docker host, use a hostname that the containers can reach and that matches its TLS certificate.
3. Build and start both services.

   ```sh
   docker compose build web
   docker compose up -d --pull never
   docker compose ps
   ```

4. Configure your HTTPS reverse proxy to point to the selected loopback port. Once the web service is running, create your first Owner and enrol their authenticator.

   ```sh
   docker compose exec web python manage.py createsuperuser
   docker compose exec web python manage.py enable_totp OWNER_EMAIL
   ```

   Add the private setup URI to an authenticator that accepts TOTP links, or enter its secret manually. The same command resets a lost authenticator.

Example Nginx directives inside the HTTPS virtual host:

```nginx
client_max_body_size 27m;
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Real-IP $remote_addr;
}
```

Redirect HTTP to HTTPS at the proxy. Keep the web service private behind the proxy, overwrite the forwarded headers as shown, and keep proxy caching disabled. The application trusts these headers for HTTPS and sign-in throttling. Run one web worker and one mail worker per installation.

The Docker container names are `trust-portal-<project>-web` and `trust-portal-<project>-mail`. Use a distinct Compose project name for each new installation on the same host. Keep the project name of an existing installation to reuse its data volume and network. Use `web` and `mail` as the service names in Compose commands.

## Manage the portal

Open `/manage/` or select **Manage** in the main navigation. Everyone signs in with an email address. Owners use an authenticator during sign-in. MFA is required by default for administrators. An Owner can change an administrator’s requirement under **Manage → Accounts → Edit account → Administrator MFA**. Changing the requirement revokes that administrator’s sessions. Their verified session opens Manage directly.

| Screen | What you can do |
| --- | --- |
| **Overview** | Open common management tasks and see pending account approvals and access requests. |
| **Documents** | Add a PDF with a category, public teaser, minimum access level, and optional agreement. Preview the uploaded draft, then choose **Publish** under **Versions**. Upload replacements from the same page, restore a retained version, or review recorded agreement acceptances. |
| **Categories** | Add and edit the categories used by the public library. Move documents out of a category before deleting it. |
| **Accounts** | Review account requests, import customers from CSV, create customers, assign access levels, enable or disable accounts, send password resets, and delete accounts. Customer tiers are Public, Basic, Pro, and Expert. Higher tiers include lower tiers. The signed-in account is marked **You**. Admins can manage customer accounts. Owners can manage accounts and assign roles, including Owner. Keep at least one active Owner. After granting a privileged role, use `enable_totp EMAIL_ADDRESS` to enrol its authenticator. |
| **Access requests** | Review a request, open the customer account to update their tier, and mark the request handled. The portal also emails the inbox configured in Settings. |
| **Subscribers** | Review subscription status and import a UTF-8 CSV with an `email` column. New recipients receive a confirmation link. |
| **Settings** | Edit homepage copy, team description, logo URL, colours, font, and the access-request inbox. Use **Manage webfonts** to configure or add a webfont. |

The homepage shows the number of published documents in each category. Visitors can search titles, category names and teasers from the homepage or within a category. Those fields and category descriptions are public. Search excludes drafts, PDF contents and access agreements.

Publishing or restoring a version emails confirmed subscribers. Published Public documents can be opened or downloaded by anyone. Signed-in accounts at the Public tier can access Public documents and request access to higher tiers. When a Public document has an agreement, signed-out visitors must accept it in their browser session. Signed-in acceptances are recorded against the account. The portal uses local accounts and manual access grants. Outgoing HTML emails use the site's active colours, font, and logo, with a plain-text alternative.

To verify a new installation, publish a sample PDF and try it with a customer account. Check the teaser and access request at a lower tier, agreement acceptance after granting access, and delivery of a password reset and a document update.

### Edit the homepage

Open **Manage → Settings** to update the homepage introduction, team introduction, and site logo. Choose **Edit team members** to add, edit, or remove public profiles with a name, role, short description, and one optional portrait per member. Logos and portraits accept PNG, JPEG, and WebP files up to 5 MB. For portraits, use a square image with the face centred. The recommended size is 800 × 800 pixels. Uploaded images are stored with the portal database.

## Single sign-on

An Owner can configure one OpenID Connect provider under **Manage → Settings → Single sign-on**. Use the provider’s exact HTTPS issuer URL, register the callback URI shown on the page, and enable authorization code flow with S256 PKCE. Enter the client ID and select the provider’s token endpoint authentication method. Set `SSO_CLIENT_SECRET` in the web service environment and recreate the container before enabling SSO. The secret is kept out of the portal database and management screen.

Users first sign in with their existing portal account, then use **Single sign-on** in the site navigation to connect their provider identity. After linking, they can use the provider on the sign-in page. The portal continues to control roles and document tiers. Portal MFA requirements also apply to SSO sign-ins. Password sign-in remains available, and SSO creates no accounts automatically.

## Onboard customers

From **Sign in → Request an account**, a customer supplies their work email and customer or company name. Open **Manage → Accounts → Account requests** to match the request to your customer records, select an access level, and approve or decline it.

Set **Manage → Settings → Email for access requests** to receive an email for each new website account request. It includes the company, work email, requested document, access level and a **Review account request** link to the approval screen. Requests without a document show the default Basic level. Duplicate pending requests and CSV imports do not trigger emails. If the inbox is blank, administrators can still review account requests in Manage.

When a visitor requests an account from a restricted document, the request includes the document title and required access level. The review screen preselects the current level. Confirm or change it, then choose **Approve and send setup email** to create the account and grant access in one step. The selected level covers all documents at that level and below. Customers must still accept any required agreements.

For bulk onboarding, open **Manage → Accounts → Import accounts** and upload a UTF-8 CSV. The `email` column is required. `company` and `tier` are optional. The tier can be Public, Basic, Pro, or Expert and defaults to Basic.

```csv
email,company,tier
sam@example.com,Example Company,Pro
```

Imported entries go to the same approval list. Select one or more requests and choose **Approve and send setup email**. Approval queues a password setup link. Customers use their email address to sign in. The link expires one hour after generation. If it expires, use **Forgot your password?** or send another link from the account page. Use **Access requests** for existing customers who need a higher tier for a document.

## Try the fictional demo

On a fresh installation, run `docker compose exec web python manage.py seed_demo` after the web service starts. For local development, run `python manage.py seed_demo` after running `python manage.py init_db`. The command loads the Alder Quay Systems homepage with three fictional compliance team profiles and AI-generated portraits. It also publishes two sample PDFs each under Reports, Certificates, and Policies, with a mix of Basic, Pro, and Expert access. The SOC 2 report preview demonstrates the agreement dialog.

Use a separate demo data volume if you also run a real portal. The demo command refuses a database that already has branding or documents and creates no accounts or notification emails. The original PDFs live in `output/pdf/`; the certificate specimens and audit report are clearly marked as fictional.

## Screenshots

The homepage and sign-in page show the live Roels Cyber Corp portal. The library and dashboard use fictional accounts and sample documents.

### Homepage

![Roels Cyber Corp homepage with a lighthouse, document search, category folders and the compliance team](docs/screenshots/security-home.jpg)

<details>
<summary>Sign-in page</summary>

![Sign-in form with links to reset a password or request an account](docs/screenshots/security-sign-in.jpg)

</details>

### Document library

![A Basic user can view the ISO/IEC 27001 certificate and request Pro access to the ISO 9001 certificate](docs/screenshots/security-library.jpg)

### Manage dashboard

![Manage dashboard with sections for documents, accounts, requests, categories, subscribers and settings](docs/screenshots/security-manage.jpg)

### Mobile

<p align="center">
  <img src="docs/screenshots/security-mobile-home.jpg" alt="Mobile homepage with search and document folders" width="40%">
  <img src="docs/screenshots/security-mobile-library.jpg" alt="Mobile certificate library with access levels and actions" width="40%">
</p>

## Optional document chat

**Ask Trust Centre** lets signed-in customers ask questions about selected PDFs. Choose one answer provider per installation. A hosted API handles generation without running Ollama or a GPU on the portal server. Local Ollama remains the default. Chat starts disabled.

### How uploaded PDFs become the knowledge base

1. Select **Use in chat** under **Manage → Documents**. Once chat is enabled, the offline indexer extracts text from the current published version into a local SQLite full-text index. It records page numbers and rebuilds the index when a new version goes live. Image-only PDFs need a text layer. Encrypted PDFs and files over 300 pages are skipped.
2. With an API provider, go to **Manage → Settings → Chat assistant → Document sources** and choose **Allow excerpts** for each version that may be shared. Existing local selections start unapproved. Publishing or restoring a version clears approval. Changing the provider, API endpoint or model requires enabling chat for that configuration and approving its sources.
3. When a customer asks a question, the portal searches for matching words in eligible documents. Access levels and agreement acceptance work as they do for downloads. For example, a Basic customer cannot get a Pro certificate through chat. If there is no match, the answer provider receives nothing.
4. The provider receives instructions, the question (up to 500 characters) and at most two numbered excerpts (up to 850 characters each). The PDF files, search index and account records stay on the server. No training or hosted file store is needed. The portal checks access again before showing an answer, validates citation numbers and links them to the published PDF pages. A citation cannot guarantee accuracy. Check the original wording.

Each question stands alone. The portal does not save chat history. Excerpts or questions can contain confidential information. Review the provider's terms, retention settings and your sharing permissions before enabling an API. OpenAI requests set `store: false`. [Other retention rules can still apply](https://developers.openai.com/api/docs/guides/your-data). **Stop sharing** prevents future use of a version by the API. It cannot recall data already sent. Uncheck **Use in chat** to remove a document's passages from the local index too.

<details>
<summary>See how administrators approve individual document versions</summary>

![Document sources in Chat assistant settings with one sample certificate approved for OpenAI and five documents kept local](docs/screenshots/chat-sources.jpg)

</details>

### Set up a hosted chat API

1. Set these values in the server's private `.env`. This example uses the [OpenAI Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create/). Replace the placeholder with your own API key. Use a model available to your API account.

   ```dotenv
   CHAT_PROVIDER=openai
   CHAT_MODEL=gpt-4.1-mini
   CHAT_API_KEY=replace-with-your-provider-key
   COMPOSE_PROFILES=chat-api
   ```

   | CHAT_PROVIDER | API |
   | --- | --- |
   | `openai` | [OpenAI Responses](https://developers.openai.com/api/docs/quickstart) |
   | `anthropic` | [Anthropic Claude Messages](https://platform.claude.com/docs/en/api/messages/create) |
   | `gemini` | [Google Gemini Chat Completions](https://ai.google.dev/gemini-api/docs/openai) |
   | `mistral` | [Mistral Chat Completions](https://docs.mistral.ai/api/endpoint/chat) |
   | `openai-compatible` | A trusted HTTPS gateway with Bearer authentication, `messages` and `max_tokens`. Also set `CHAT_API_URL` to the full endpoint, such as `https://gateway.example.com/v1/chat/completions`. |

   Use the matching key and model ID when changing providers. API usage may incur charges. Keep keys out of Git. The supplied Compose file passes the keys only to the web service. If you use a custom storage location, mount it at `/data` for `chat-indexer` as well.

2. Start or update the web, mail and offline indexing services. The `chat-api` profile in `.env` also applies to future `./update.sh` runs. It leaves Ollama out of the stack.

   ```sh
   docker compose --profile chat-api up -d --build web mail chat-indexer
   ```

3. In **Manage → Settings → Chat assistant**, check the provider and model, enable chat and save. Select and approve documents as described above. Wait for **Indexed** and **Excerpts allowed**, then try a question containing a term from the PDF. On a timeout or API error, the portal offers matching page links. It never switches to a different provider automatically.

### Optional DeepL question translation

For customers asking in a different language from the PDFs, set a [DeepL API key](https://developers.deepl.com/docs/getting-started/auth) and the [target language](https://developers.deepl.com/api-reference/translate/request-translation) of the documents. This example targets English. For Dutch PDFs, use `NL`.

```dotenv
DEEPL_API_KEY=replace-with-your-deepl-key
DEEPL_TARGET_LANG=EN-GB
```

Apply the change to the web service.

```sh
docker compose up -d --no-deps web
```

Customers opt in separately for each question. DeepL receives only the question for translation, potentially even when search finds no match. The portal searches using translated and original terms. The answer model sees the original question and the approved excerpts and is asked to reply in the customer's language. If translation fails, search continues with the original wording. Leave the DeepL settings empty to keep translation off, including on local-only installations.

### Set up chat with bundled Ollama

Run the commands below from the portal's deployment directory.

1. Add the model name to `.env`. This small model is a starting point for CPU-only hosts.

   ```dotenv
   CHAT_PROVIDER=ollama
   CHAT_MODEL=qwen2.5:1.5b
   ```

2. Start the portal, PDF indexer, and local-only Ollama service. Ollama has no published port.

   ```sh
   docker compose --profile chat up -d --build
   ```

3. Once Ollama has started, download the model. If you choose a different model, use the same name here and in `.env`.

   ```sh
   docker compose exec ollama ollama pull qwen2.5:1.5b
   ```

4. Open **Manage → Settings → Chat assistant** and enable chat.
5. In **Manage → Documents**, check **Use in chat** and save. With local Ollama, the current published version is available once indexed.

### Use a separate Ollama host

Disable cloud features on your Ollama server and keep the connection within a trusted network. Set its private address and the name of an installed model in the portal's `.env`.

```dotenv
CHAT_PROVIDER=ollama
CHAT_OLLAMA_URL=http://ollama.internal:11434
CHAT_MODEL=qwen2.5:1.5b
```

Start the portal and indexer, then enable chat and select documents as described above.

```sh
docker compose up -d --build web mail chat-indexer
```

### Upgrade a chat-enabled installation

For an API provider, keep `COMPOSE_PROFILES=chat-api` in `.env` and run the usual update.

```sh
./update.sh
```

With bundled Ollama, include the chat profile in the update.

```sh
COMPOSE_PROFILES=chat ./update.sh
```

With a separate Ollama host, update the portal and then recreate the indexer if its image changed.

```sh
./update.sh
docker compose up -d --pull never chat-indexer
```

If you use a host directory for portal data, give `chat-indexer` the same `/data` mount as `web` and `mail`. The chat index contains excerpts from private PDFs and is stored in the same SQLite database. Include the indexer when stopping services for a filesystem backup or restore.

### Chat hardware and performance

Trust Centre and the PDF indexer do not require a GPU. Ollama runs the model on the CPU by default in the bundled Compose profile, with a two-CPU allowance, a 3 GB memory limit, and one generation at a time. A small quantized model such as `qwen2.5:1.5b` is suitable for testing the setup. Response time depends on CPU speed, the amount of document text in the prompt, and the length of the answer.

On a four-core Intel Celeron N3450 host with 7 GiB of RAM and Ollama limited to two CPUs, a 35-token test prompt took about 14 seconds to process before generation. A real ISO 9001 question with about 260 input tokens hit the 45-second timeout even with the model already loaded. On timeout, the portal shows matching page links the customer can access.

For customer-facing use, benchmark representative document questions on a modern CPU or an Ollama-supported GPU before enabling chat. A GPU is optional and is the better starting point when consistent response times matter. Size system RAM or GPU memory for the chosen model, context length, and concurrent requests. For GPU acceleration, use a GPU-enabled Ollama deployment on the same host or point `CHAT_OLLAMA_URL` at a separate private host. [Ollama hardware support](https://docs.ollama.com/gpu) · [Ollama context and memory guidance](https://docs.ollama.com/context-length)

Check the CPU/GPU split on the machine running Ollama.

```sh
ollama ps
```

For the bundled Docker service, run this from the portal directory.

```sh
docker compose exec ollama ollama ps
```

## Maintain

For a new release, update the version in [`portal/__init__.py`](portal/__init__.py) before tagging it. The footer displays the version bundled with the running app.

- Back up the `portal-data` volume, including `portal.sqlite3` and the `private/` PDFs. Stop both services before taking or restoring a filesystem backup so database and files represent the same point in time. Preserve the `.env` separately.
- Run `./update.sh` from your deployment checkout after backing up. The script fast-forwards `main`, rebuilds the image shared by web and mail, restarts the services as needed, and shows their status. The web container initializes the database on startup.
- Check queued password resets, account setup emails, access requests, and subscriber notifications with `docker compose logs --tail=50 mail`. Failed deliveries retry with backoff. The web service sends admin-triggered password resets directly.
- Configure the proxy and WAF to keep reset and setup tokens, subscription tokens, and SSO callback query strings out of logs. Avoid logging referrers or credential form bodies. Preserve the app's `Referrer-Policy` response header.
- Keep the app's data volume off the public web root. Serve only the app's static assets directly.


### Store portal data in a host directory

To use a host path instead of the default Docker-managed volume, add this to `compose.override.yaml` alongside `compose.yaml`. Merge it into the existing `services` section if you already have an override file.

```yaml
services:
  web:
    volumes:
      - /srv/storage/trust-centre:/data
  mail:
    volumes:
      - /srv/storage/trust-centre:/data
```

Replace `/srv/storage/trust-centre` with an absolute path on the Docker host. Both services must mount the same directory at `/data`. Use a local filesystem for the live SQLite database and give container user ID `10001` write access to the directory and its contents.

For an existing installation, run `docker compose stop web mail` and copy the full contents of the existing `portal-data` volume to the host directory before applying the override. This preserves the database, uploaded PDFs, logo, and team portraits. Run `docker compose up -d` to start both services with the new mount.

## Local development

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export DEBUG=1 MAIL_CONSOLE=1
python manage.py init_db
python manage.py createsuperuser
python manage.py enable_totp OWNER_EMAIL
python manage.py run --host localhost --port 8000
```

Run `python manage.py send_queue --watch` in another shell with the same environment to see queued messages in its console.

Run `DEBUG=1 python -m unittest portal.tests` for the focused workflow checks.

## Webfonts

Chromatica is the default. To use it on devices without a local copy, open **Manage → Settings → Manage webfonts → Chromatica** and enter URLs for your licensed WOFF2 files. Regular and Medium are the primary weights. You can also supply the matching oblique files. Fonts served from another domain must allow cross-origin requests from the portal. The system fallback is used until the files are available.

To add another font family, use **Add webfont**, supply at least the Regular WOFF2 URL, and select the family in **Portal settings**. The system sans, serif, and mono choices are also available.

## License

Trust Centre v1.6.1 is source-available. The current distribution is free for uses permitted by the [PolyForm Noncommercial License 1.0.0](LICENSE). Other uses require a separate paid commercial license from the copyright holder. For example, a for-profit company operating a trust portal for its customers needs a commercial license, even if visitors access it for free.

For commercial terms and pricing, contact [the maintainer, Roels](https://github.com/roelsroels). The license change applies to the current distribution. Third-party dependencies and any webfonts you configure have their own licenses.
