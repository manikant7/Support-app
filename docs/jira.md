# Connect Jira Cloud

Tickets here and work items in Jira can be kept the same, in both directions. This page is for the administrator who
sets it up. You need the global permission **Administer Jira**, or someone who has it.

Jira Service Management, Jira and its business projects all work. Jira Data Center does not, because its interface is
a different one.

## 1. Choose an account in Jira

Everything that support-app does in Jira is done by one account, and its name appears there. Use one that nobody else
uses, either:

- a **service account**, under **Directory > Service accounts** in Atlassian Administration, or
- a normal account with an email address of its own.

It needs access to Jira, and for Jira Service Management also a licence as an agent. Comments and changes by this account
are recognised as coming from here. If a person uses the same account, what they write in Jira is not copied.

In each project that you want to connect, give it these permissions:

| Permission | Needed for |
|---|---|
| Browse projects | Everything |
| Create issues | New work items, and finding out which fields there are |
| Edit issues | Changing fields |
| Transition issues | Changing the status |
| Assign issues | Changing the assignee |
| Modify reporter | Setting the reporter, if you map it |
| Add comments | Copying messages and notes |
| Delete own comments | Removing an internal note at once if Jira did not hide it |
| Create attachments | Copying files |

Also give it the global permission **Browse users and groups**. Without it, nobody can be found by email address, so
assignees and reporters stay as they are.

If the project uses security levels, the account only sees the work items whose level it may see.

Put the field **Labels** on the screen for creating work items. Each one that is created from here gets a label such as
`support-app-123`. If the connection breaks at the wrong moment, the label shows that it was already created, so that no
second one is made.

## 2. Create an API token

**With scopes (recommended), and for every service account.** For a normal account, open
[API tokens](https://id.atlassian.com/manage-profile/security/api-tokens) and choose **Create API token with scopes**. For
a service account, open it in Atlassian Administration and choose **Create credentials > API token**. Select Jira and the
scopes `read:jira-work`, `write:jira-work` and `read:jira-user`.

Such a token needs the **cloud ID** of your site. Open `https://<your site>.atlassian.net/_edge/tenant_info` in a browser
to see it. It is not the ID of your organisation.

**Without scopes.** Choose **Create API token**, and leave the cloud ID empty.

A token is shown once, and expires after a year at the latest. Note the date. When it has expired, the connection is
paused until you enter a new one.

## 3. Enter the connection

| Field | What to enter |
|---|---|
| Address of the site | `https://example.atlassian.net`. The address of any page there will do. |
| Email address of the account | The one that the token was created for |
| API token | From step 2 |
| Cloud ID | Only for tokens with scopes |
| Secret of the webhook | From step 4 |
| Type of new work items | Such as `Task`. Only used if you do not map the type. |
| Show comments from projects without customers | See [comments](#comments) |
| Role that may read internal notes | See [comments](#comments) |

## 4. Create the webhook

Jira uses it to report changes at once. Without it, they are only found when support-app asks for them regularly.

1. In Jira, open **Settings > System > WebHooks** and choose **Create a WebHook**.
2. As the **URL**, enter the address that support-app shows. Jira must be able to reach it from the internet.
3. Choose **Generate secret**, and enter the same secret in support-app. Jira does not show it again. Requests without a
   valid signature are refused.
4. As the filter, enter `project in (ABC, DEF)` with the keys of your projects.
5. Choose **created**, **updated** and **deleted**, both for issues and for comments.
6. Leave **Exclude body** off, and choose **Create**.

A lost webhook does no harm. The change is found by the next regular check.

## What is copied

**Fields.** These can be mapped: summary, description, status, priority, type, assignee, reporter, due date, environment,
and custom fields of the types short text, paragraph, number, date, date and time, dropdown with one choice, radio buttons, URL,
and one person. A field with a single checkbox becomes yes or no. Numbers from apps, such as story points, work too.

Only fields on the screen for creating work items are found. If the types of a project have different fields, you see all of
them together.

**Not copied** are labels, components, versions, sprints, linked work items, subtasks, worked time, votes, approvals, request types,
fields with several choices and cascading fields. Subtasks are never created. Deleting is never copied, in either direction.

**Work items that move.** They are still recognised in another project, with their new key.

### Status

Jira only allows the steps of its workflow. A status that cannot be reached in one step from the current one is not set,
and the message lists those that can. support-app does not go through other statuses, because each
step can send emails or start automation.

If a step asks for a resolution, *Done* is entered, or the first one if there is no *Done*. If it asks for something else, it is
not taken. So give the account a step without other required fields.

### Text

Formatting is kept: headings, lists, tasks, tables, links, quotations, code, bold, italic and struck through. The rest
becomes text: mentions (`@Ann`), emoji, dates and status labels. Panels become quotations. Colours, underlining and
the layout of columns are lost. Pictures inside a text become `[file: name]`.

> If you change a description here that has pictures, mentions or panels in Jira, they are also replaced there.

Jira allows 32,767 characters in a text. Longer ones are refused.

### Comments

Internal notes must never reach customers, so a comment is internal here unless it is certain that it is public.

**In Jira Service Management**, a reply to the customer is public here, and an internal note is internal. Notes from here
become internal notes there. A comment that is restricted to a role or group is internal.

**In all other projects**, Jira knows no customers and no internal comments. So:

- Comments written there are internal here. Turn on **Show comments from projects without customers** only if everyone who
  writes there knows that customers can read it. Comments that are restricted to a role or group stay internal.
- Public messages from here become normal comments.
- Internal notes from here are only sent if you enter a **role that may read internal notes**. They are then restricted to this
  role. The account must be a member of it. Everyone else in the Jira project does not see them.

### Files

Files are copied in both directions. Files from Jira are internal here, because Jira does not say whether a file belongs to an
internal note. Files from here are not shown in the customer portal of Jira Service Management, unless someone there adds them to a
reply. The size limit is the one in Jira's settings.

### People

People are matched by email address. Most people hide theirs in Jira. They are still found if Jira finds exactly one person for
the address. Nobody is created in Jira. Someone can only be the assignee if they have the permission **Assignable user**.

## Limits

- Work items that are created from here in Jira Service Management have no request type. Agents see them, but they are not in the customer
  portal. An automation rule in Jira can set the type.
- Jira limits how many requests it answers. If that happens, support-app waits as long as Jira asks for, and then continues. One
  work item allows 20 changes in 2 seconds and 100 in 30 seconds.
- Changes of many work items at once can take some minutes to arrive.

## When something does not work

| Message | What to do |
|---|---|
| Answered 401 | The token has expired, belongs to another email address, or has too few scopes. A token with scopes also needs the cloud ID. |
| Jira wants a CAPTCHA | Sign in to Jira once in a browser with this account. |
| There is no Jira with this address or cloud ID | Check both. |
| The account in Jira is not allowed to create work items in this project | Give it the permission **Create issues**. |
| Labels must be on the screen | Add the field **Labels**, as described in step 1. |
| Jira's workflow does not allow this change of status | Add a step to the workflow, or map the status to another one. |
| Jira may show an internal note to customers | Open the comment in Jira at once and check it. The account could not remove it. |
| The signature is missing or wrong | Enter the same secret in Jira and in support-app. |
