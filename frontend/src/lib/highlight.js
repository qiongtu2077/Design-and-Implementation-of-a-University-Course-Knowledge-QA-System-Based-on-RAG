/** 原文高亮：忽略空白，把证据片段对应到原文页中的字符区间。 */

/** 去除空白并记录每个保留字符在原文中的位置。 */
function compact(text) {
  const chars = [];
  const positions = [];
  for (let index = 0; index < text.length; index++) {
    if (!/\s/.test(text[index])) {
      chars.push(text[index]);
      positions.push(index);
    }
  }
  return { chars, positions };
}

/** 最长公共子串（滚动数组动态规划），已匹配的位置不再参与。 */
function longestCommon(a, b, usedA, usedB) {
  let best = 0;
  let endA = 0;
  let endB = 0;
  let previous = new Uint16Array(b.length + 1);
  let current = new Uint16Array(b.length + 1);
  for (let i = 1; i <= a.length; i++) {
    if (usedA[i - 1]) {
      previous.fill(0);
      continue;
    }
    for (let j = 1; j <= b.length; j++) {
      if (!usedB[j - 1] && a[i - 1] === b[j - 1]) {
        const length = previous[j - 1] + 1;
        current[j] = length;
        if (length > best) {
          best = length;
          endA = i;
          endB = j;
        }
      } else current[j] = 0;
    }
    [previous, current] = [current, previous];
  }
  return { length: best, startA: endA - best, startB: endB - best };
}

/** 压缩后的区间映射回原文区间 [start, end)。 */
function toRange(positions, start, length) {
  return [positions[start], positions[start + length - 1] + 1];
}

/** 合并重叠或只隔着空白的区间。 */
function merge(ranges, text) {
  const sorted = [...ranges].sort((left, right) => left[0] - right[0]);
  const merged = [];
  for (const range of sorted) {
    const last = merged[merged.length - 1];
    if (last && (range[0] <= last[1] || !text.slice(last[1], range[0]).trim()))
      last[1] = Math.max(last[1], range[1]);
    else merged.push([...range]);
  }
  return merged;
}

/**
 * 返回证据在原文页中的高亮区间。整段能匹配时直接定位；
 * 跨页片段或中间有被过滤的水印时，取最多 4 段最长公共子串。
 */
export function highlightRanges(pageText, snippet, maxSegments = 4) {
  if (!pageText || !snippet) return [];
  const page = compact(pageText.slice(0, 30000));
  const quote = compact(snippet.slice(0, 4000));
  if (!quote.chars.length || !page.chars.length) return [];
  const exact = page.chars.join("").indexOf(quote.chars.join(""));
  if (exact >= 0) return [toRange(page.positions, exact, quote.chars.length)];
  const usedA = new Uint8Array(quote.chars.length);
  const usedB = new Uint8Array(page.chars.length);
  const ranges = [];
  for (let round = 0; round < maxSegments; round++) {
    const { length, startA, startB } = longestCommon(
      quote.chars,
      page.chars,
      usedA,
      usedB,
    );
    if (length < (round ? 12 : 6)) break;
    usedA.fill(1, startA, startA + length);
    usedB.fill(1, startB, startB + length);
    ranges.push(toRange(page.positions, startB, length));
  }
  return merge(ranges, pageText);
}

/** 按高亮区间把原文切成普通段与高亮段，供模板逐段渲染。 */
export function segments(text, ranges) {
  const parts = [];
  let cursor = 0;
  for (const [start, end] of ranges) {
    if (start > cursor) parts.push({ text: text.slice(cursor, start), mark: false });
    parts.push({ text: text.slice(start, end), mark: true });
    cursor = end;
  }
  if (cursor < text.length) parts.push({ text: text.slice(cursor), mark: false });
  return parts;
}
