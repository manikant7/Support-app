import { createContext, use, type ComponentProps } from "react";
import ReactMarkdown, { defaultUrlTransform, type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

/** A link to a person. The only address here that browsers do not know. */
const MENTION = /^mention:([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/i;

const ReaderId = createContext<string | undefined>(undefined);

function LinkOrMention({ href, children }: ComponentProps<"a">) {
  const readerId = use(ReaderId);
  const mentioned = href && MENTION.exec(href)?.[1];
  if (mentioned) {
    const isReader = mentioned.toLowerCase() === readerId;
    return <span className={isReader ? "mention mention-self" : "mention"}>{children}</span>;
  }
  return (
    <a href={href} target="_blank" rel="noopener noreferrer nofollow">
      {children}
    </a>
  );
}

const components: Components = {
  a: ({ href, children }) => <LinkOrMention href={href}>{children}</LinkOrMention>,
  // Loading an image from elsewhere would tell its owner who reads the ticket, and when.
  img: ({ src, alt }) => (
    <a
      href={typeof src === "string" ? src : undefined}
      target="_blank"
      rel="noopener noreferrer nofollow"
    >
      {alt || (typeof src === "string" ? src : "")}
    </a>
  ),
};

const urlTransform = (url: string, name: string) =>
  name === "href" && MENTION.test(url) ? url : defaultUrlTransform(url);

/** Shows text written by users. HTML in it is displayed as text, never interpreted. Mentions of the
 * person with `readerId` stand out. */
export function Markdown({ children, readerId }: { children: string; readerId?: string }) {
  return (
    <div className="markdown">
      <ReaderId value={readerId}>
        <ReactMarkdown
          remarkPlugins={[remarkGfm]}
          components={components}
          urlTransform={urlTransform}
        >
          {children}
        </ReactMarkdown>
      </ReaderId>
    </div>
  );
}
