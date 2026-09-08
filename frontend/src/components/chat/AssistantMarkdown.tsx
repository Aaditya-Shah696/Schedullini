// Renders assistant markdown (react-markdown + remark-gfm); bare course
// codes become clickable links via remarkCourseLinks.ts. Split from
// ChatPane.tsx for isolated testing.
import ReactMarkdown, { defaultUrlTransform, type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import styled from "styled-components";

import remarkCourseLinks from "./remarkCourseLinks";

function markdownComponents(onCourseClick: (code: string) => void): Components {
  return {
    // handles both course-code links and genuine markdown links (e.g. citations)
    a({ href, children }) {
      if (href?.startsWith("course:")) {
        // decode: mdast-util-to-hast percent-encodes URLs, so "course:CS 225" arrives as "course:CS%20225"
        const code = decodeURIComponent(href.slice("course:".length));
        return (
          <CourseLink type="button" onClick={() => onCourseClick(code)} data-cy="course-link">
            {children}
          </CourseLink>
        );
      }
      return (
        <a href={href} target="_blank" rel="noreferrer noopener">
          {children}
        </a>
      );
    },
  };
}

export default function AssistantMarkdown({
  text,
  onCourseClick,
}: {
  text: string;
  onCourseClick: (code: string) => void;
}) {
  return (
    // skipHtml: never trust model output as markup. urlTransform: exempts
    // our `course:` pseudo-scheme from react-markdown's URL sanitizer
    // (which otherwise strips unrecognized schemes).
    <ReactMarkdown
      remarkPlugins={[remarkGfm, remarkCourseLinks]}
      skipHtml
      urlTransform={(url) => (url.startsWith("course:") ? url : defaultUrlTransform(url))}
      components={markdownComponents(onCourseClick)}
    >
      {text}
    </ReactMarkdown>
  );
}

const CourseLink = styled.button`
  display: inline;
  border: none;
  background: none;
  color: #cc4c04;
  font-weight: 600;
  font-size: inherit;
  font-family: inherit;
  cursor: pointer;
  padding: 0;
  text-decoration: underline;
  text-underline-offset: 2px;

  &:hover {
    color: #d94f00;
  }
`;
