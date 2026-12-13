# Connect ServiceNow

support-app can exchange tickets with a ServiceNow instance in both directions: incidents, problems,
changes, catalogue requests, and any other table that extends `task`. This guide is for a ServiceNow administrator.

It has been tested against an imitation of ServiceNow, not yet against a real instance. **Try it with a developer or
test instance first**, and go through the [checks](#check-before-production) at the end.

## What you need

- Administrator rights in ServiceNow, to create a user, a role and an OAuth client
- The Washington DC release or later for OAuth. Otherwise use a password
- An instance that support-app can reach over HTTPS. ServiceNow only has to reach support-app if you want
  the [business rule](#5-optional-report-changes-at-once)

## 1. Create the integration user

Under **User Administration > Users**, create a user only for this connection, for example `support.app`.

| Field | Value |
|---|---|
| User ID | Remember it. It is how support-app recognises its own comments |
| Time zone | **GMT**. ServiceNow may read times in queries in the zone of the user. support-app refuses to work with another one, because it could miss changes |
| Language | English, or the language whose labels you want |
| Web service access only | Yes |

Never use the account of a person, because every change by support-app appears under this name.

## 2. Give it rights

The user can only synchronise what it is allowed to see and change. It needs:

| Table | Rights | Why |
|---|---|---|
| `task` and each linked table | Read all fields, create, write | The tickets. For incidents, the role `itil` usually has these |
| `sys_journal_field` | Read | Comments and work notes |
| `sys_attachment` | Read, create | Files |
| `sys_user` | Read `user_name`, `name`, `email`, `active`, `time_zone` | To match people by email address |
| `sys_db_object`, `sys_dictionary`, `sys_choice` | Read | Tables, fields and choices |

New instances let only administrators read some of these system tables. Create a role such as `support_app_integration`,
and add an access control rule of type *record* and operation *read* for each table, once for the table (`sys_dictionary`) and once for its
fields (`sys_dictionary.*`). Do not give the role `admin` or `personalize_dictionary`, which can change the instance.

Two warnings:

- Read access to `sys_journal_field` covers the journals of **all** tables, including HR cases and others that are
  confidential. Limit the rule with a condition, for example that `name` is one of the linked tables.
- ServiceNow ignores changes to fields that the user may not write, and leaves out fields that it may not read, without an
  error. If a field stays empty in support-app or never changes in ServiceNow, look at its access rules first.

## 3. Create the OAuth client

1. Check that the plugin **OAuth 2.0** is active, and that the system property
   `glide.oauth.inbound.client.credential.grant_type.enabled` exists and is `true`. If it is missing, create it with the type *true | false* in the global scope.
2. Open **System OAuth > Application Registry**, choose **New**, then the OAuth endpoint for external clients. In newer
   releases, choose the new inbound integration experience, and there **Client credentials grant**.
3. Set **OAuth Application User** to the integration user. If the form does not have this field, add it with **Configure > Form Design**. Without a user,
   ServiceNow refuses the client.
4. If you use REST API authentication scopes, allow the Table API and the Attachment API.
5. Save, and copy the client ID and the client secret.

For a developer instance, the user ID and a password are enough. Leave both OAuth fields empty then.

## 4. Enter the connection in support-app

| Field | Meaning |
|---|---|
| Address of the instance | Such as `https://example.service-now.com`, without a path |
| User ID | The one from step 1, also with OAuth |
| OAuth client ID and secret, or password | One of the two |
| Only these tickets | Optional, see below |
| Resolution code and notes | Used when ServiceNow demands them to resolve a ticket, and nobody entered them. The code is the **value** of the choice. Without these, resolving an incident from support-app usually fails |
| Language of choices | For which the instance has labels, usually `en` |
| Webhook secret | Only for step 5 |

Testing the connection checks the credentials, that they belong to this user, its time zone, and that the system tables
can be read. Then link a table to a project and choose which fields and statuses correspond to each other.

### Only some tickets

The filter is an encoded query, which you get by right-clicking the filter of a list and choosing **Copy query**, for example
`assignment_group.name=Service Desk^active=true`. It can contain conditions and `OR`, but no scripts, sorting or "new criteria" (`^NQ`).
Every linked table must have the fields, because ServiceNow would otherwise ignore the condition and return everything.

The filter decides which tickets are found. A ticket that was linked before is no longer found by asking for changes when it
stops matching. So do not filter by `active=true` if you want to know when tickets are closed.

## 5. Optional: report changes at once

Without this step, support-app asks for changes regularly. With it, changes arrive within seconds.

1. Create a secret, such as with `openssl rand -base64 32`, and enter it as the webhook secret.
2. Create two system properties of type *string*: `support_app.webhook_url` with the address of the webhook that support-app
   shows, and `support_app.webhook_secret` with the same secret. Mark the second as private, and set its read and write roles to `admin`.
3. Under **System Definition > Business Rules**, create these rules, with **Advanced** selected and the script that
   support-app shows with the connection (it is also in
   [`business_rule.js`](../packages/connector-servicenow/src/supportapp_servicenow/business_rule.js)):

| Table | When | Operations | Condition |
|---|---|---|---|
| Each linked table | async | Insert, Update | Your filter, if you have one |
| Each linked table | after | Delete | |
| `sys_attachment` | async | Insert | `current.table_name == "incident"`, or your tables |

Deletion needs a rule of its own, because the record may no longer be available to an asynchronous rule.

The script sends only the name of the table and the ID of the record, never content. It signs them together with the time
(HMAC with SHA-256), and support-app refuses requests with a wrong signature or a time more than 5 minutes off. It does
not wait for an answer and does not repeat a request that failed, but nothing is lost, because support-app still asks
regularly.

## What is synchronised

| | |
|---|---|
| Fields | Text, HTML, numbers, yes/no, dates, choices and references to users, including fields that you added. HTML is converted to and from Markdown |
| Status | The field `state`, with the choices of that table |
| Comments | **Additional comments** are visible to customers. **Work notes** are always internal, and internal notes only ever become work notes |
| Files | New files in both directions |
| Deletion | Never copied. support-app marks the link for a person to look at |

Markdown in plain text fields and journals is sent as it is, so people see `**bold**` in ServiceNow. HTML that a journal contains in
`[code]` tags is converted. These tags are disabled in texts that support-app sends, so that nobody can smuggle HTML into ServiceNow.

### Priority

In incidents and problems, ServiceNow calculates the priority from impact and urgency and does not let people choose it. So support-app only reads it there. To influence it,
map **impact** and **urgency**. In other tables, the priority can be set if it can be set in ServiceNow.

### What is not synchronised

- References to other things than users: assignment group, configuration item, location, company, parent
- Lists, durations, currencies, variables of catalogue items, approvals, time worked
- Changes to comments, and files that were deleted
- Old choices that are no longer active. Tickets keep them, but support-app cannot set them

## Limits

- **Files have no visibility in ServiceNow.** Files from there are internal in support-app. A file that is sent to ServiceNow can usually
  be seen by everyone who can see the record, **including the caller in the portal**.
- A table stands for exactly its own records. Records of a table that extends `incident` belong to that one, which you can link separately.
- Texts that are longer than the field in ServiceNow are cut off and end with "…".
- A person is only matched if exactly one active user has the email address.
- For subcategories and other dependent choices, support-app does not check whether the values fit together.
- The mandatory fields that support-app knows are those in the dictionary. Those from UI policies do not apply to integrations, and those from data
  policies and business rules appear as an error with ServiceNow's explanation.
- Each time it asks for changes, support-app needs a few requests for each table. If your instance has rate limit rules, allow for them. It waits as long as ServiceNow tells it to.

## When something does not work

| Message | Likely reason |
|---|---|
| ServiceNow refused the OAuth client | Wrong secret, the property from step 3 is not `true`, or the client has no OAuth Application User |
| The credentials do not belong to this user | The user ID is not that of the OAuth Application User |
| Set the time zone to GMT | It must be set in the user record, not only as the default of the instance |
| User Not Authorized | No read rights for that table, or "Allow access to this table via web services" is off |
| ServiceNow refused the change: … Data Policy Exception | Mandatory fields are missing. For resolving, set the resolution code and notes |
| … was aborted by Business Rule | A rule of your instance does not allow the change, such as a jump between states |
| ServiceNow ignored the comment | The user may not write `comments` or `work_notes` |
| Is the instance awake? | Developer instances go to sleep. Open it in a browser |

## Check before production

Instances differ. In a test instance, check that:

1. the connection test succeeds with the integration user, not with an administrator;
2. a comment by the integration user, an additional comment and a work note by someone else arrive, with the right visibility;
3. a ticket that only got a comment is found without the business rule, which means that **Updated** changed;
4. a new file on an old ticket is found;
5. an incident can be resolved and reopened from support-app, and cancelled if you use that;
6. the rules from step 5 report a new, a changed and a deleted record.
