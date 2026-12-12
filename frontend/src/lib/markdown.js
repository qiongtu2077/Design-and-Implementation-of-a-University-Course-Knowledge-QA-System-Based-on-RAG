import { marked } from "marked";
import DOMPurify from "dompurify";

/**
 * 仅渲染经过清理的 Markdown，避免资料内容生成可执行 HTML；
 * cite 为真时把回答中的 [n] 引用编号渲染为可点击的角标。
 */
export function markdown(text, cite = false) {
  let html = marked.parse(text || "");
  if (cite)
    html = html.replace(
      /\[(\d{1,2})\]/g,
      '<sup class="cite" data-cite="$1" title="查看证据 $1">$1</sup>',
    );
  return DOMPurify.sanitize(html);
}
