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
- [For everyone](#for-everyone): signing in, your account, writing text, searching articles
- [For customers](#for-customers): asking for help, following a request
- [For agents](#for-agents): the ticket list, working on a ticket, service levels, articles
- [For managers](#for-managers): projects, workflow, fields, service levels, catalogue
- [For administrators](#for-administrators): people, project access, system status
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

## For everyone

### Sign in

Open the address your organisation gave you.

- **With a password:** enter your email address and password, and choose **Sign in**.
- **With single sign-on:** choose **Continue with …**. You only see this if your organisation has set
  it up.

**The first time**, an administrator sends you a link for choosing a password. It works once, and
for three days. A password needs at least 12 characters. A few unrelated words work well.

**Forgot your password?** Ask an administrator for a new link. support-app does not send emails yet.

You stay signed in on a device until you sign out, do not use it for 7 days, or signed in more than
30 days ago. On a shared computer, always choose **Sign out** at the top right.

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
4. Choose **Create a password link** next to their name, and send them the link over a channel you
   trust. Anyone who has it can set the password. With single sign-on, this is not needed.

| Role | Can |
|---|---|
| **Customer** | Send and follow requests, read articles for customers |
| **Agent** | Work on tickets, write articles, add customers |
| **Manager** | Also change projects, calendars, teams and customer organisations |
| **Administrator** | Also manage people and their access, and see the system status. Always sees all projects |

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

- **All projects, including new ones** is the default, also for people who are added by single sign-on.
- A limited manager who adds a project can also open it.
- Not limited are the lists of people, customer organisations, teams and calendars. All staff can see
  the names and email addresses of customers, and managers share the calendars.
- If someone loses a project while a ticket in it is assigned to them, it stays assigned. Look through
  their tickets and assign them to someone else.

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
support-app does not send emails yet. Customers see replies in the portal.

**I sent an internal note as a reply, or the other way round.**
This cannot be undone. Write another message that puts it right. If it contained a password, change the
password.
