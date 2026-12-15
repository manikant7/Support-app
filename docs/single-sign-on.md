# Single sign-on

support-app works with any OpenID Connect provider. For SAML, put Keycloak or a similar broker in
between. People with a password can still sign in with it.

## Set up

1. Register a **web application** (a confidential client, authorization code flow) with your
   provider. Use this redirect address, with your own host name:

   `https://support.example.com/api/v1/auth/oidc/callback`

2. Set these values in `.env` for Compose. On Kubernetes, use the names with `SUPPORTAPP_` in front,
   and keep the client secret in your Secret.

   | Setting | Value |
   |---|---|
   | `PUBLIC_URL` | The address people open, such as `https://support.example.com` |
   | `OIDC_ISSUER` | The provider's issuer, exactly as it appears in its discovery document |
   | `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | From the registration |
   | `OIDC_NAME` | Shown on the button: "Continue with ..." |
   | `OIDC_DEFAULT_ROLE` | Role for people without an account: `customer`, `agent` or `none` (the default), which refuses them |
   | `OIDC_TRUST_EMAIL` | See below. Off by default |

| Provider | Issuer |
|---|---|
| Microsoft Entra ID | `https://login.microsoftonline.com/TENANT-ID/v2.0` |
| Google | `https://accounts.google.com` |
| Okta | `https://YOUR-ORG.okta.com` |
| Keycloak | `https://keycloak.example.com/realms/REALM` |

Only Dex has been tested so far. Reports about other providers are welcome.

## Which account people get

The first time, people are matched to an existing account by email address. After that the
provider's permanent ID is used, so a changed address does not matter.

Matching requires the provider to say that the address is verified. Some, including Entra ID,
normally do not. `OIDC_TRUST_EMAIL=true` accepts such addresses.

**Turn that on only if your organisation controls every account in the directory.** If people can
choose their own address there, they could take over a colleague's account here. Never combine it
with a multi-tenant issuer such as `.../common/v2.0`.

With `OIDC_DEFAULT_ROLE=agent`, everyone your provider lets in becomes staff. They start with no projects, and see no
tickets until an administrator gives them some under **Administration → People**. They can already see the
names of other people, teams and customers. With a public provider such as Google, that is anyone at all, so keep `none` there.
