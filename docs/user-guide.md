# User guide

This guide is for everyone who uses support-app in a browser. Find your role, then read the part
for it:

| You are | You want to | Read |
|---|---|---|
| **Customer** | Get help and follow your requests | [For everyone](#for-everyone), [For customers](#for-customers) |
| **Agent** | Answer customers and work on tickets | The above, and [For agents](#for-agents) |
| **Manager** | Decide how projects work | The above, and [For managers](#for-managers) |
| **Administrator** | Manage people and access | The above, and [For administrators](#for-administrators) |

Agents, managers and administrators are together called **staff**. Each of these roles can do
everything the one before it can. To install or run support-app, see the [README](../README.md)
instead.

**Contents**

- [Words used here](#words-used-here)
- [For everyone](#for-everyone): signing in, finding help, your account, writing text, mentions, notifications, searching articles
- [For customers](#for-customers): asking for help, following a request, using email
- [For agents](#for-agents): the ticket list, working on a ticket, canned replies, following, service levels, articles
- [For managers](#for-managers): projects, workflow, fields, service levels, catalogue, automation
- [For administrators](#for-administrators): people, project access, email, webhooks, Jira and ServiceNow, system status
- [Who can see what](#who-can-see-what)
- [Questions and problems](#questions-and-problems)

## Words used here

| Word | Meaning |
|---|---|
| **Ticket** | One problem or wish, with everything said and done about it. Customers see it as a **request** |
| **Key** | The short name of a ticket, such as `SUP-12`. It never changes |
| **Project** | A group of tickets with its own rules, such as "Customer support". Its key is the first part of every ticket key in it |
| **Requester** | The person who needs something |
| **Assignee** | The one member of staff who is responsible at the moment |
| **Team** | A group of staff that tickets can be given to |
| **Customer organisation** | A company whose people can see each other's requests |
| **Service level** | How quickly a ticket must be answered and solved |
| **Catalogue** | Common requests, each with its own form |
| **Knowledge base** | Articles that answer common questions |
| **Mention** | Someone's name with @ in a message, which tells them about it |
| **Rule** | Something that support-app does by itself when something happens to a ticket |
| **Connection** | The link to another system, such as Jira, that keeps tickets the same in both |

## For everyone

### Sign in

Open the address your organisation gave you.

- **With a password:** enter your email address and password, and choose **Sign in**.
- **With single sign-on:** choose **Continue with …**. You only see this if your organisation has set
  it up.

**The first time**, an administrator sends you a link for choosing a password. It works once, and
for three days. A password needs at least 12 characters. A few unrelated words work well.

**Forgot your password?** Choose **Forgot your password?** below the form, and enter your email address. If it has
an account that can use a password, a link arrives within a few minutes. Also check your spam folder.
If your organisation has not set up email, the page tells you to ask an administrator for a link instead.

You stay signed in on a device until you sign out, do not use it for 7 days, or signed in more than
30 days ago. On a shared computer, always choose **Sign out** at the top right.

### Find help

Choose the **question mark** at the top right. The help opens in a separate tab, so nothing that you are writing is
lost. It contains this guide, and the guides for administrators who connect Jira, ServiceNow or single sign-on. Choose a
subject from the index, or search the open guide with Ctrl+F.

### Your account and the look of the pages

Choose your name at the top right to change your password. This signs you out on all other devices.
To change your name or email address, ask an administrator.

**Theme**, next to your name, switches between light and dark. **System** follows your device.

### Write text

Descriptions, messages and articles use Markdown, a simple way of formatting text:

| You type | You get |
|---|---|
| `**important**` | **important** |
| `- milk` on a line of its own | An item in a list |
| `1. Open the page` | A step in a numbered list |
| `` `error 502` `` | `error 502`, for codes and commands |
| `[our page](https://example.com)` | A link |
| `> what they said` | A quotation |
| ` ``` ` on the lines before and after | A block of text that keeps its shape, for logs |

Leave an empty line between paragraphs. Pictures are not shown inside text. Attach them as files
instead.

### Mention someone

In a message on a ticket or request, type `@` and the beginning of a name. A list of people appears below the
field. Choose with the arrow keys and Enter, or click a name. Escape closes the list.

Whoever you mention is told about it. You are only offered people who can read the message:

| You write | You can mention |
|---|---|
| An internal note | Staff who can open the project |
| A reply to a customer | The same, the requester, and colleagues in the customer's organisation who can see the ticket |
| A message as a customer | People who have written on the request, and your own colleagues who can see it |

You can mention up to 20 people in one message. Mentions work in messages, not in descriptions and articles.

### Notifications

The bell at the top shows how many you have not read. Choose it to see them all, and one of them to open its ticket.
**Mark all as read** clears the number.

Choose your name at the top right, and find **Tell me about** to decide what you hear of. Each kind has two
boxes: **Here** means the bell, and **By email** means an email.

| Kind | For | At first |
|---|---|---|
| Mentions of me | Everyone | Both |
| Tickets assigned to me | Staff | Both |
| My tickets that are due soon | Staff | Both, 30 minutes before |
| Overdue tickets assigned to me | Staff | Both |
| Comments on my tickets and those I follow | Staff | Only the bell |
| Tickets assigned to my teams | Staff | Off |

You never hear of what you did yourself. Read notifications are deleted after 30 days, and all others after 90.

### Find an article

Choose **Knowledge base** and type what you are looking for. Articles with any of your words are
found, best match first, so you can also type a whole question.

## For customers

### Ask for something

1. On the **Home** page, choose what comes closest from the list.

   Nothing fits? Choose **Something else** below the list.
2. Write a **Subject**: one line that says what you need, such as "The invoice export is empty".

   While you type, articles that may already answer you appear. They open in a new tab, so nothing
   you typed is lost.
3. Fill in the other fields. Only those without "optional" are needed.
4. Add a **Description**. For a problem, the most useful things are what you did, what happened, and
   what you expected instead.
5. Attach screenshots or files, if they help. Each can be up to 25 MB unless your organisation has
   changed that.
6. Choose **Send request**.

You then see your request and its key. Mention the key if you talk to the support team elsewhere.

### Follow your requests

**My requests** lists them, split into **Open**, **Resolved and closed** and **All**. If you belong to a
customer organisation, you also see your colleagues' requests, with their names.

Open a request to see what has happened. The page looks for news every 30 seconds. Under the title
is the status, and what it means:

| You read | What to do |
|---|---|
| We have received your request. | Nothing |
| We are working on it. | Nothing |
| We are waiting for an answer. | Read the last message and reply |
| We think this is solved. | Nothing if it is. If not, reply, and the request is opened again |
| This request is closed. | Send a new request if you still need help |

The name of the status itself is chosen by the support team, so it can differ between requests.

### Reply, or add a file

Write under **Your message** at the bottom, attach files if you like, and choose **Send reply**. Pressing
Ctrl+Enter (⌘+Enter on a Mac) also sends. You can do this at any time until the request is closed, for
example to say that it has become more urgent.

Messages and files cannot be changed or deleted after sending. Never send passwords.

### Use email instead

If your organisation has set up email, you do not have to open the portal:

- **To ask for something,** write to the support address. You get a confirmation with the key of your request. The
  subject becomes the title, and attached files are added.
- **To reply,** answer any email about the request. Only the new part of your text is added, not what you
  quoted.
- If the request is closed, your answer opens a new one that refers to it.

Write from the address you sign in with, or your message may not be recognised as yours. Automatic answers, such as
out-of-office messages, are ignored.

## For agents

### The ticket list

**Tickets** shows all the work in the projects you can open. Choose a view first, then narrow it down:

| View | Shows |
|---|---|
| **My tickets** | Unfinished tickets assigned to you |
| **Unassigned** | Unfinished tickets that nobody has taken |
| **All open** | All unfinished tickets |
| **Resolved and closed** | Finished tickets |
| **All tickets** | Everything |

- **Filters:** by project, priority and team. Once you choose a project, you can also filter by its
  ticket types.
- **Sort by:** last updated, newest, most urgent, or **due soonest**.
- **Search:** finds words in titles and descriptions, parts of words in titles, and ticket keys.
  Put a phrase in quotation marks to find it exactly. A minus sign excludes a word: `invoice -pdf`.
  Messages are not searched.

The address in your browser includes your filters, so you can bookmark them or send them to a
colleague.

**Due** shows when the next service level ends. Orange means less than an hour. Red means overdue.

The list updates itself when colleagues or customers do something.

### A good way to work

1. Start with **All open**, sorted by **Due soonest**.
2. Open a ticket and choose **Assign to me**, so that nobody else starts on it too.
3. Send a first reply. This ends the time for the first response.
4. If you need something from the customer, ask, and set a status that means waiting. The time for
   the resolution then stands still.
5. When it is solved, say so in a reply and set the status to resolved.

### The ticket page

The left side holds the title, the description and everything that happened. The right side holds
the details. **Changes to the details are saved at once.** Only the title, the description and the
project's own fields have an edit button and a form.

| Detail | Good to know |
|---|---|
| **First response, Resolution** | Only there if the project has [service levels](#service-levels) |
| **Status** | Your project decides which ones exist, and may only allow certain changes |
| **Assignee** | Only people who can open the project can be chosen |
| **Team** | Any team |
| **Impact, Urgency** | If both are set, they determine the priority, as shown below |
| **Priority** | Choose it yourself unless both of the above are set |
| **Type** | Such as incident or request |
| **The project's own fields** | Choose **Edit fields** to change them. Empty ones are hidden until then |

| | Urgency high | Urgency medium | Urgency low |
|---|---|---|---|
| **Impact high** | Urgent | High | Normal |
| **Impact medium** | High | Normal | Low |
| **Impact low** | Normal | Low | Low |

Impact is how many people or how much business is affected. Urgency is how soon it gets worse.

Below the details are articles that may fit the ticket.

### Reply, or write a note

At the bottom, choose the kind of message before you write:

- **Reply** goes to the customer.
- **Internal note** is only for staff. It has another colour, and customers never see it.

Attached files follow the same choice. Ctrl+Enter (⌘+Enter) sends.

> **Check the kind before sending.** Messages and files cannot be changed or deleted afterwards.

When a customer replies to a ticket that is waiting or resolved, it goes back to the first status that
means "in progress". You do not have to watch for that.

### Canned replies

For texts that you write often, choose **Insert a canned reply** below the message. Type to search, and choose with the
arrow keys and Enter. The text is put where your cursor is, with the names of this ticket filled in. Change it before
you send it.

**Manage canned replies** in the same window leads to the list. Everyone can write their own. Managers can also share them
with everyone in a project or in all projects. For texts with names in them, use placeholders:

| Placeholder | Becomes |
|---|---|
| `{{requester.name}}` | The person who needs something |
| `{{me.name}}` | You |
| `{{ticket.key}}`, `{{ticket.title}}` | Such as SUP-12, and its title |
| `{{ticket.status}}`, `{{ticket.type}}` | |
| `{{project.name}}`, `{{customer.name}}` | The project, and the customer's organisation |
| `{{assignee.name}}`, `{{team.name}}` | |

What has no value is left out.

### Follow a ticket

Followers hear of every reply and note. You follow a ticket automatically once it is assigned to you, someone mentions you in it, or
you write something. Choose **Follow** to hear of a ticket without doing any of these, and
**Stop following** when you have heard enough.

### Answer by email

You can answer a notification by email. Your answer becomes an **internal note**, unless an administrator allows replies to
customers for that mailbox. support-app only trusts an answer to an email that it sent to you. If you
write to the support address from scratch, your message is treated like one from anyone else.

### Working at the same time as others

You see other people's changes within about a second. If two people change the same ticket at once,
the second one is told, and nothing is overwritten. Check what your colleague did, then make your
change again.

Every change is kept in the activity of the ticket, with the old and the new value.

### Create a ticket for someone

Choose **New ticket**, for example after a phone call. Type a few letters under **Requester** and choose
the person from the list. The customer then sees the ticket in their portal, if the project is open to
customers. Leave the field empty if the ticket is your own.

Someone new? Choose **Add a customer**. They can sign in once an administrator has given them a password
link, or with single sign-on.

You can also use the **Catalogue**, as customers do. That creates a ticket with you as the requester.

### Service levels

A project can promise how quickly tickets are dealt with. Two times are measured:

| | Starts | Stands still | Ends |
|---|---|---|---|
| **First response** | When the ticket is created | Never | With the first public reply or file from staff, or when the ticket is resolved |
| **Resolution** | When the ticket is created | While the status means waiting | When the ticket is resolved or closed |

Only working time counts, according to the project's calendar. With working hours from 9:00 to 17:00,
a ticket that arrives at 16:00 and must be answered within two hours is due at 10:00 on the next
working day.

| The ticket shows | Meaning |
|---|---|
| Due in 3 hours | The time is running |
| Overdue since … | It is over, and the work is not done |
| Paused with 5h left | It stands still. This much working time is left |
| Met | Done in time |
| Missed | Took too long |

- Internal notes do not count as a response.
- If a ticket is opened again, the resolution time continues from where it stopped. The time in between
  does not count.
- If the priority changes, the new target counts from the beginning. A ticket that becomes urgent can
  therefore be overdue at once.

Customers never see these times.

### Write articles

Any member of staff can write in the knowledge base. Choose **Knowledge base**, then **Write an article**.

**Who can read it** has three levels:

- **Draft, only for staff:** not finished. All staff can read and edit it.
- **Staff:** for colleagues.
- **Staff and customers:** also for customers, and suggested to them while they write a request.

**Project** limits an article to people who can open that project. Choose **No particular project** for
everyone.

Good titles use the words that customers use: "Reset your web shop password" rather than
"Authentication". Titles count more than the text when searching.

**Versions** shows every earlier version and who wrote it. To go back to one, open it, copy what you need,
and edit the article. Articles cannot be deleted. Set one to **Draft** to take it away from customers.

## For managers

Everything here is under **Administration**. If you are limited to some projects, you can only change
those.

### Projects

Choose **Projects**, then **Add a project**.

- **Key:** 2 to 10 letters and digits. It is part of every ticket key, so it can never change.
- **Open to customers:** all customers can send requests here. They only see their own and their
  organisation's. Leave it off for internal work.

**Edit** changes these later, and can **archive** a project. Its tickets stay and can still be worked on, but no new ones
can be created. Projects cannot be deleted.

A new project has the statuses New, Open, Waiting, Resolved and Closed, and the types Request and
Incident. You can start at once and adapt it later under **Settings**.

In **Settings**, changes take effect when you choose **Save**. If you leave before that, they are lost.

### Workflow

Each status has a name of your choice and a **meaning**, which tells support-app what to do:

| Meaning | What happens |
|---|---|
| **New** | New tickets get the first status with this meaning |
| **In progress** | Tickets come here when a customer replies to one that is waiting or resolved |
| **Waiting** | The resolution time stands still. The customer reads that an answer is needed |
| **Resolved** | The work is done. The customer can still open it again by replying |
| **Closed** | Final. Customers can no longer reply |

You need at least one status each for new and in progress, and one for resolved or closed. The meaning of
an existing status cannot change. Add another status instead.

**Only allow certain changes of status** lets you say, for each status, where tickets can go from there.
For example, you can make sure that tickets are reviewed before they are resolved. A customer's reply is
not held back by these rules.

> Use a status that means waiting only if you need something from the **customer**, because the customer
> is told so. Does waiting for a supplier also stop the clock in your agreement? Then you can use
> one for that as well, but tell the customer in a reply that they have nothing to do.

A status can only be removed when no ticket has it any more.

### Ticket types

Types are names for kinds of work, such as incident, request or question. The first one is the default.
They help with filtering and do not change how tickets behave.

### Fields

Fields store what your project needs to know, such as a serial number. A field can be text, a number, a
date, a list of choices, or yes or no. Its kind cannot change later.

| Choice | Effect |
|---|---|
| **Must be filled in** | Forms that show the field cannot be sent without it. It does not affect existing tickets until someone edits their fields |
| **Open to customers** | Customers see the field on their requests, and are asked for it under **Something else** |

Removing a field hides what was entered in it, also if you add a field with the same name again.

### Calendars

A calendar says when your team works. You need one before you can set service levels, and several
projects can share it.

1. Choose **Calendars**, then **Add a calendar**.
2. Choose the time zone of your office. Daylight saving time is taken care of.
3. Set the hours of each day. **+** adds a second period, for a day with a break. For around the clock,
   use 00:00 to 00:00.
4. Add public holidays. They do not repeat, so add the next year's in time.

When you change a calendar, the due times of running tickets are calculated again within a few moments.

### Service levels

In the settings of a project, choose **Service levels**, then **Add service levels**.

1. **For:** choose **Everyone else** for the general rule. Add another one for a customer with a special
   agreement. It then replaces the general rule for that customer completely.
2. **Calendar:** when the time counts.
3. For each priority, enter the time for a first response and for a resolution. Write it like `30m`,
   `4h` or `1h 30m`. Leave a field empty for no target.

This is **working time**. If you work 8 hours a day, two days are `16h`.

New targets apply to new tickets. Existing ones keep theirs until their priority changes or they are
opened again.

### Catalogue

An entry in the catalogue is a form for something people often ask for. In the settings of a project,
choose **Catalogue**, then **Add to the catalogue**.

- **Name, summary, category:** how people find it. Entries with the same category are shown together,
  also across projects.
- **Instructions:** shown above the form. Say what you need to know, and how long it usually takes.
- **Fields to ask for:** any of the project's fields. They are asked for even if they are not open to
  customers.
- **The new tickets get:** type, priority and team. This sorts requests without anyone looking at them.
- **Offered at the moment:** turn this off to hide an entry without deleting it.

Customers see entries of projects that are open to them. Staff see those of all projects they can open.

### Automation

Rules do routine work. In the settings of a project, choose **Automation**, then **Add a rule**. A rule has three parts:

| Part | Says | Examples |
|---|---|---|
| **When** | What sets it off. One of several is enough | A ticket is created. A customer replies. A status has lasted for 48 hours |
| **If** | Which tickets it applies to. You can leave this empty | Priority is urgent. Title contains "invoice". Team is empty |
| **Then** | What it does, in this order | Set the team. Add a note. Reply to the customer. Send an email to a team |

**Before you switch a rule on,** enter the key of a ticket under **Try it**. You see which conditions are met and what would
happen. Nothing is changed or sent.

How rules work together:

- They run from top to bottom, and later ones see what earlier ones did. Use the arrows to change the order.
- What a rule does never sets off another rule.
- Conditions are checked against the ticket as it is when the rule runs, a moment after the event.
- If one action is not possible, the others still happen.
- A rule does nothing more to a ticket after ten times within an hour. This ends an endless exchange with an automatic
  answer from the other side.
- An automatic reply does not count as the first response.

Rules about time use plain hours, not working hours, and are checked every five minutes. They act once for
each time that a ticket gets into the state, and leave alone those that had already been in it for that long when you switched the rule on.

**Log** shows what a rule did in the last 30 days, and any errors. A rule that refers to something deleted, such as a
removed status, is marked and skipped as a whole until you correct it.

Example: to close what customers do not answer, use **When** "a status has lasted for some time", with "waiting" and 336 hours, and
**Then** "reply to the customer" and "set the status".

### Teams and customers

- **Teams:** add one, then edit it to choose its members. A member of staff can be in several.
- **Customers:** these are the organisations. People in the same one see each other's requests. Any
  agent can also create people and choose their organisation while creating a ticket.

## For administrators

### People

**Administration → People** lists everyone.

1. Choose **Add a person** and enter their name, email address and role.
2. For a customer, choose their organisation. Without one, they only see their own requests.
3. For an agent or manager, choose their [projects](#limit-staff-to-some-projects).
4. Choose **Send a link by email** next to their name. Without a mailbox, choose **Create a password link**
   instead, and send them the link over a channel you trust. Anyone who has it can set the password.
   With single sign-on, neither is needed.

| Role | Can |
|---|---|
| **Customer** | Send and follow requests, read articles for customers |
| **Agent** | Work on tickets, write articles, add customers |
| **Manager** | Also change projects, calendars, teams and customer organisations |
| **Administrator** | Also manage people and their access, email, webhooks and connections, and see the system status. Always sees all projects |

**When someone leaves,** edit them and turn off **Can sign in**. They are signed out at once. Their name stays on
everything they did, and you can assign their open tickets to others. People cannot be deleted.

You cannot change your own role or block yourself. If nobody can sign in as an administrator any more,
the person who runs the server can
[restore one](developer-guide.md#administration-commands).

### Limit staff to some projects

Edit an agent or manager. Under **Projects**, choose **Only these** and then their projects.

For all other projects, it is as if they did not exist: no tickets, files, history, search results,
live updates, catalogue entries or articles. Nobody can assign them tickets there. This takes effect at
once, also while they are signed in.

- **All projects, including new ones** is the default for people you add here.
- **Staff who are added by single sign-on start with no projects.** They see a message that says so, until you
  choose projects for them. Nobody tells you about new people, so look at the list now and then.
- A limited manager who adds a project can also open it.
- Not limited are the lists of people, customer organisations, teams and calendars. All staff can see
  the names and email addresses of customers, and managers share the calendars.
- If someone loses a project while a ticket in it is assigned to them, it stays assigned. Look through
  their tickets and assign them to someone else.

### Set up email

With a mailbox, customers hear about their requests, and can open and answer them by email. Staff get notifications, and
everyone can ask for a new password. Choose **Administration → Email**, then **Add a mailbox**.

1. Enter the address, and the name that people see as the sender.
2. **Use for everything else:** turn this on for one mailbox. It sends password links, and emails about projects
   without a mailbox of their own.
3. Choose how support-app signs in to the servers, as described below.
4. **Sending:** enter the SMTP server, its port and encryption. Usually this is port 587 with STARTTLS.
5. **Receiving**, if you want that: enter the IMAP server, usually with port 993 and TLS, and the project for new
   tickets. Customers can only write to projects that are open to them.
6. Choose **Save**, then **Test**. The page says what is wrong if one of the servers refuses.

| Choice | Effect |
|---|---|
| **Accept email from people without an account** | They become customers. Otherwise their emails are listed as problems |
| **Let staff answer customers by email** | Otherwise their answers to notifications become internal notes |

Use a mailbox that nothing else uses. Only what arrives after you set it up is read, about once a minute.

**Microsoft 365.** An administrator of your Microsoft directory does this once:

1. In Microsoft Entra, register an application. Copy its application ID and directory ID, and create a client secret.
2. Under **API permissions**, add the application permissions `SMTP.SendAsApp` and `IMAP.AccessAsApp` of Office 365 Exchange Online,
   and grant admin consent.
3. In Exchange Online PowerShell, give the application access to this one mailbox. The object ID is that of the
   **enterprise application**, not of the registration. `Get-ServicePrincipal` then shows the ID for the last two commands:

   ```
   New-ServicePrincipal -AppId APPLICATION_ID -ObjectId OBJECT_ID
   Add-MailboxPermission -Identity support@example.com -User SERVICE_PRINCIPAL_ID -AccessRights FullAccess
   Add-RecipientPermission -Identity support@example.com -Trustee SERVICE_PRINCIPAL_ID -AccessRights SendAs
   ```

4. Make sure that authenticated SMTP is allowed for the mailbox.
5. Here, choose **Microsoft 365**, with the servers `smtp.office365.com` (587, STARTTLS) and `outlook.office365.com` (993, TLS).

**Google Workspace.** Create a service account with a JSON key. In the Admin console, under **Security → Access and data control → API
controls → Manage Domain Wide Delegation**, add its client ID with the scope `https://mail.google.com/`. Here, choose
**Google Workspace**, with the servers `smtp.gmail.com` (587, STARTTLS) and `imap.gmail.com` (993, TLS). For a private Gmail
account, use a username and an app password instead.

**Recent problems** on the same page lists what could not be sent or read, with a button to try again.

> Sender addresses can be forged. support-app lets an email do no more than the customer could do in the portal, and never gives
> it the rights of staff. A message from someone who does not belong to a request becomes an internal note.

### Webhooks

A webhook tells another program when something happens to tickets. Choose **Administration → Webhooks**, then **Add a webhook**. Enter
the address, the events, and the projects if you do not want all of them. You then see a secret **once**. The program at the
other end needs it to check that requests really come from here.

- **Send test** tries it out. **Deliveries** shows what was sent in the last 30 days, and the answers.
- If the other end cannot be reached, support-app tries again for about a day. After three days without any success, it switches
  the webhook off.
- Internal notes are only included if you choose so.

The format is described in the [developer guide](developer-guide.md#webhooks).

### Jira and ServiceNow

You can keep working in Jira Cloud or ServiceNow and have the same tickets here. Fields, comments and files are copied
within seconds or minutes, in the directions you choose. Each part of the other system, such as a Jira project, belongs to one
project here.

**First, prepare an account in the other system.** Follow [Connect Jira Cloud](jira.md) or
[Connect ServiceNow](servicenow.md). Both connectors have been tested only against imitations of those systems, so **try it
with a test site first**.

**Then connect:**

1. Open **Administration → Connections** and choose **Add a connection**. Enter the account, save, and choose **Test**.
2. Choose **Link a project**, then the part of the other system and the project here. This is only a draft: nothing is copied yet.
3. Choose the **direction**. The default, *Only from there to here*, never writes anything in the other system.
4. Check **which fields belong together**. The suggestions are often right, but look at every value marked *Not mapped*.
5. Choose **Show the preview** to see how the newest tickets would look here, and what is still missing.
6. Choose which existing tickets to copy, and then **Start**. Old tickets keep their dates, and nobody is notified about them.

**If both sides change the same field** before they have been synchronised, the rule of that field decides: the newer change counts,
ours counts, the other system counts, or *Ask a person*. With the last one, neither side is overwritten until somebody chooses, on the ticket or under
**Decisions**.

**What customers see.** Public comments from the other system are public here, and the customer gets them by email
like any other reply. If it is not certain that a comment is public, it becomes an internal note. Internal notes and
internal files stay here. You can turn on sending the notes, but never the files.

**On a ticket**, *Other systems* shows its counterpart, when it was last synchronised, and **Sync now**.

**Good to know**
- Deleting a ticket in the other system never deletes the one here. It appears under **Problems**, where you can end the link.
- Comments and files that are edited or deleted later stay as they were on the other side.
- People are matched by email address. If that does not work, choose them under **People**.
- If the other system refuses the account, for example because a token has expired, everything waits. Edit the connection,
  test it, and choose **Continue**. Nothing is lost.
- A connection that has been used can be paused but not deleted. Otherwise everything would be copied twice if you
  connected the same system again.
- **Log** shows what was copied during the last 30 days.

### System status

**Administration → System status** shows whether the database, the file storage and the background worker
are running. Tell the person who runs the server if one of them is unavailable.

## Who can see what

| | Customer | Staff |
|---|---|---|
| Tickets | Own ones and those of their organisation, in projects open to customers | All in their projects |
| Replies and files for the customer | Yes | Yes |
| Internal notes and files | Never | Yes |
| Priority, assignee, team | Not shown | Yes |
| Impact, urgency, service levels | Never | Yes |
| Project's own fields | Only those open to customers | Yes |
| History of changes | No | Yes |
| Articles | Only those for customers | All in their projects, also drafts |

A ticket's customer organisation is that of the requester when the ticket was created. It does not change
if the person moves to another organisation later.

## Questions and problems

**I cannot see a ticket that a colleague can see.**
You may be limited to other projects. Ask an administrator. "This ticket does not exist" appears in both
cases.

**The priority is grey.**
Impact and urgency are both set, and determine it. Set one of them to **Not set** to choose yourself.

**A status is missing from the list.**
Your project only allows certain changes. A manager can change this under **Settings → Workflow**.

**A ticket is overdue although nobody could work on it.**
Check whether its status meant waiting. Also ask a manager whether the calendar has the right hours and
holidays.

**There are no due times.**
The project has no service levels for this priority, or had none when the ticket was created.

**A file cannot be uploaded.**
It is probably too large. Compress it, or share a link to it.

**"Too many attempts" when signing in.**
Wait 15 minutes. If you did not try to sign in yourself, tell an administrator.

**The customer did not get an email.**
Ask them to check their spam folder. Then ask an administrator to look at **Administration → Email**. Only public replies are sent, and only
to the requester. Customers always see replies in the portal, too.

**An email did not become a ticket.**
It can take a minute. Automatic answers and mailing lists are ignored. So is mail from strangers, unless the mailbox accepts it.
An administrator can see what was refused under **Recent problems**.

**I cannot find someone to mention.**
You are only offered people who can read the message. For a colleague, check whether they can open the project.

**I am new and see no projects.**
Ask an administrator for access. Staff who first sign in with single sign-on start without projects.

**A rule did nothing.**
Look at its **Log**, and use **Try it** with the ticket. Was the ticket changed by another rule? That never sets off a rule.

**I sent an internal note as a reply, or the other way round.**
This cannot be undone. Write another message that puts it right. If it contained a password, change the
password.
