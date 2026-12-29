# Changelog

Changes to Trust Centre from the initial commit onward, grouped by the release that first included them.

## [v1.6.1](https://github.com/roelsroels/trust-centre/releases/tag/v1.6.1) · 2026-12-29

- Added an option for administrators to delete declined account requests.

## [v1.6](https://github.com/roelsroels/trust-centre/releases/tag/v1.6) · 2026-12-29

- Added email alerts for new website account requests with the company, work email, document, access level and a link to review the request.
- Included the requested document and its required access level in account requests so administrators can approve both in one step.
- Added a **Request an account** button alongside **Sign in** for visitors requesting access to a restricted document.
- Fixed document covers overlapping the title, summary and access level on the document detail page.

## [v1.5](https://github.com/roelsroels/trust-centre/releases/tag/v1.5) · 2026-12-23

- Added a Content Security Policy to portal pages. Scripts and API requests stay on the portal's own origin, and browsers block inline scripts and framing.
- Authorised custom branding styles with a fresh nonce for each response. Restricted remote logos and fonts to their configured HTTPS origins.
- Restricted form submissions to the portal's origin except on the sign-in and connection pages when OpenID Connect is enabled.
- Added regression tests for branding, sign-in redirects, password resets and the separate PDF sandbox policy.

## [v1.4](https://github.com/roelsroels/trust-centre/releases/tag/v1.4) · 2026-12-13

- Added optional document chat via OpenAI, Claude, Gemini, Mistral and compatible HTTPS endpoints, with local search and per-version excerpt approvals. The new `chat-api` profile runs the PDF indexer without Ollama.
- Added optional DeepL question translation for multilingual document search. Customers choose whether to use it for each question.
- Redesigned the portal with a night-time lighthouse illustration, responsive category folders and matching document covers. The navy palette replaces the previous default colours. Custom colour pairs are preserved.
- Added access labels to the library and document pages to distinguish public documents, included tiers and higher-tier requests.
- Added search across published titles, category names and public teasers, plus published document counts on the homepage.
- Updated the README with desktop and mobile screenshots, chat configuration examples and a guide to document sharing.
- Updated the production image build to install Debian security updates for OpenSSL and glibc.

## [v1.3](https://github.com/roelsroels/trust-centre/releases/tag/v1.3) · 2026-12-02

- Updated the current v1.3 distribution to PolyForm Noncommercial 1.0.0 with a separate paid commercial license option. Previously distributed MIT copies retain their original terms.
- Added optional local document chat with page citations and the portal's existing document access and agreement checks.
- Shortened local model requests and added matching page links when the assistant times out.
- Documented chat hardware, tested CPU performance, and private model hosting.
- Added the running version to the portal footer and a live container security badge to the README.

## [v1.2](https://github.com/roelsroels/trust-centre/releases/tag/v1.2) · 2026-12-01

- Added a Trivy scan for fixable high and critical vulnerabilities in the container image.
- Updated Debian's `libzstd1` and removed build-only pip from the runtime image after installing dependencies.
- Added a generic Trust Centre favicon.
- Documented SMTP relay IP allowlisting and storing portal data in a host directory.

## [v1.1](https://github.com/roelsroels/trust-centre/releases/tag/v1.1) · 2026-11-29

- Added homepage editing in Manage → Settings, including logo uploads and team profiles with optional photos.

- Made email addresses the required sign-in names and added the signed-in account to Manage → Accounts. Admins can edit customer accounts. Owners can manage accounts and assign roles, with protection for the last active Owner.

- Show the signed-in username and access tier or administrative role in the header.

- Signed-in pages recheck authorization and refresh when an account or session is revoked or the user’s document tier changes.

- Added per-administrator MFA settings that Owners can manage from the account page. MFA remains required for Owners and defaults to required for administrators.

- Added server-side session revocation on sign-out, account disablement, and password changes.
- Queued public password reset requests so account lookup and SMTP delivery happen outside the web request. Reset links now open a token-free form.

- Added README badges for the release, license, Docker Compose deployment, and container runtime.
- Added repository topics and component labels. Issue templates now apply the bug and enhancement labels automatically.
- Added this changelog and linked it from the README.

## [v1.0](https://github.com/roelsroels/trust-centre/releases/tag/v1.0) · 2026-11-28

- Added owner-configured OpenID Connect sign-in. Users link existing accounts, and administrators still complete portal MFA. [f4aff7f](https://github.com/roelsroels/trust-centre/commit/f4aff7f)
- Added the Public tier for documents, customer accounts, and CSV imports. Signed-out visitors can open published Public PDFs and accept any required agreement in their browser session. [91eef52](https://github.com/roelsroels/trust-centre/commit/91eef52)
- Added a branded social sharing card to the repository. [5294a58](https://github.com/roelsroels/trust-centre/commit/5294a58)
- Reworked the README into a fresh-install guide and removed legacy migration instructions. [bb2231c](https://github.com/roelsroels/trust-centre/commit/bb2231c)
- Linked to the GitHub repository from the shared site footer. [227a63b](https://github.com/roelsroels/trust-centre/commit/227a63b)

## [v0.8](https://github.com/roelsroels/trust-centre/releases/tag/v0.8) · 2026-11-27

### Portal and administration

- Built the initial self-hosted portal with a public homepage, tiered document access, private PDFs, version history, agreements, account management, access requests, and subscriber notifications. [11de724](https://github.com/roelsroels/trust-centre/commit/11de724)
- Added the opt-in Alder Quay Systems demo with six fictional PDFs and three compliance team profiles with AI-generated portraits. [0abb4b2](https://github.com/roelsroels/trust-centre/commit/0abb4b2)
- Replaced Django with Flask and integrated the Manage interface into the main site, with compatibility for existing records, passwords, and authenticators. [be81d70](https://github.com/roelsroels/trust-centre/commit/be81d70)
- Unified customer and administrator sign-in. Administrators verify their authenticator during sign-in and can then open Manage directly. [a6c3f74](https://github.com/roelsroels/trust-centre/commit/a6c3f74)
- Applied the Burgundy, Breeze, and Coral palette. [6a2adfe](https://github.com/roelsroels/trust-centre/commit/6a2adfe)
- Set Chromatica as the default typeface and added support for configurable webfonts. [50ff334](https://github.com/roelsroels/trust-centre/commit/50ff334)
- Added customer account requests with a company name, CSV import, and approval-triggered password setup emails. [d95af40](https://github.com/roelsroels/trust-centre/commit/d95af40)

### Email

- Added Date and unique Message-ID headers to outgoing messages. [734ca32](https://github.com/roelsroels/trust-centre/commit/734ca32)
- Validated SMTP envelopes and added standards-based MIME encoding, SMTP line endings, and support for international mailbox addresses when the relay supports SMTPUTF8. [7c3d567](https://github.com/roelsroels/trust-centre/commit/7c3d567)
- Added branded HTML email with a plain-text alternative and the configured logo when available. [641d12d](https://github.com/roelsroels/trust-centre/commit/641d12d)
- Made outgoing email use the website’s active colours and font settings. [e23eaff](https://github.com/roelsroels/trust-centre/commit/e23eaff)

### Deployment and repository

- Added `update.sh` to pull changes, rebuild the Docker image, and update the Compose services. [de3189b](https://github.com/roelsroels/trust-centre/commit/de3189b)
- Documented the Compose and SMTP setup and Manage workflows. [aacf4e7](https://github.com/roelsroels/trust-centre/commit/aacf4e7)
- Licensed the project under MIT. [3b278d6](https://github.com/roelsroels/trust-centre/commit/3b278d6)
- Added homepage, library, and Manage screenshots from the fictional demo to the README. [35c07ed](https://github.com/roelsroels/trust-centre/commit/35c07ed)
- Made application files readable by the unprivileged container user when the checkout has restrictive permissions. [9fc083b](https://github.com/roelsroels/trust-centre/commit/9fc083b)
- Added `trust-portal` to the Docker container names while retaining the existing Compose project, volume, and network. [0595b0f](https://github.com/roelsroels/trust-centre/commit/0595b0f)
- Added GitHub funding configuration. [4867b50](https://github.com/roelsroels/trust-centre/commit/4867b50)
- Updated the GitHub issue templates. [ffd6eab](https://github.com/roelsroels/trust-centre/commit/ffd6eab)
- Clarified the README project title. [3159227](https://github.com/roelsroels/trust-centre/commit/3159227)
