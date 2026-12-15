/** The guides for people who use or administer the app, from `docs`. To add one, add it here. This
 * file is large because it contains their text, so only load it when someone opens the help. */

import jira from "../../../../../docs/jira.md?raw";
import serviceNow from "../../../../../docs/servicenow.md?raw";
import singleSignOn from "../../../../../docs/single-sign-on.md?raw";
import userGuide from "../../../../../docs/user-guide.md?raw";
import { readHeadings, type Heading } from "./headings";

export interface Guide {
  /** The name of the file without ".md". */
  id: string;
  audience: "everyone" | "admins";
  title: string;
  text: string;
  /** Without the title. */
  headings: Heading[];
}

const guide = (id: string, audience: Guide["audience"], text: string): Guide => {
  const [title, ...headings] = readHeadings(text);
  return { id, audience, title: title?.text ?? id, text, headings };
};

export const guides = [
  guide("user-guide", "everyone", userGuide),
  guide("jira", "admins", jira),
  guide("servicenow", "admins", serviceNow),
  guide("single-sign-on", "admins", singleSignOn),
];

/** Where a link in a guide leads: to another place in the help, to another site, or nowhere, for
 * files that only developers have. */
export function resolveLink(from: string, href: string) {
  if (/^https?:/.test(href)) return { url: href };
  const [file = "", hash] = href.split("#");
  const id = file ? file.replace(/\.md$/, "") : from;
  return guides.some((item) => item.id === id) ? { guide: id, hash } : null;
}
