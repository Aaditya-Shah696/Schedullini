// Turns bare course codes ("CS 225") into mdast `link` nodes with a
// `course:` pseudo-scheme — ChatPane's `a` override checks the href prefix.
// Only visits `text` nodes, so inline code spans / fenced blocks are never touched.
import { findAndReplace } from "mdast-util-find-and-replace";
import type { Link, PhrasingContent, Root } from "mdast";
import type { Plugin } from "unified";

// matches subject+number course codes (catalog/management/commands/sync_catalog.py's
// f"{subject_id} {number}"), word-bounded so it doesn't fire mid-token
const COURSE_CODE_RE = /\b([A-Z]{2,4} \d{3})\b/g;

const remarkCourseLinks: Plugin<[], Root> = () => (tree) => {
  findAndReplace(tree, [
    [
      COURSE_CODE_RE,
      (match: string): Link => ({
        type: "link",
        url: `course:${match}`,
        children: [{ type: "text", value: match }] as PhrasingContent[],
      }),
    ],
  ]);
};

export default remarkCourseLinks;
