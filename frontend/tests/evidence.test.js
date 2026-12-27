import { test } from "node:test";
import assert from "node:assert/strict";
import { segments, sentenceSource, sourceRanges } from "../src/lib/highlight.js";
import { readEventStream } from "../src/lib/sse.js";

/** 生成单页测试来源，使用后端的码点偏移。 */
function source(number, offset) {
  return {
    pages: [number], text: "原文", evidence: 1, version_id: "v",
    source_spans: [{page: number, page_start: offset, page_end: offset+2, chunk_start: 0, chunk_end: 2}],
  };
}

/** 同一片段的不同引用必须落到各自的原页。 */
test("表情符号及重复文字精确回查", () => {
  const turn = { evidence: [{number: 1, version_id: "v"}], answer_details: {sources: {1: source(3, 1), 2: source(3, 4), 3: source(4, 0)}}};
  const page = {number: 3, version_id: "v", text: "🔥原文、原文"};
  assert.deepEqual(sourceRanges(page,sentenceSource(turn,1)), [[2,4]]);
  const ranges = sourceRanges(page,sentenceSource(turn,2));
  assert.deepEqual(ranges, [[5,7]]);
  assert.deepEqual(segments(page.text,ranges).map(p => p.text), ["🔥原文、","原文"]);
  assert.deepEqual(sourceRanges(page,sentenceSource(turn,3)), []);
  assert.deepEqual(sourceRanges({...page,text:"🔥原文、错误"},sentenceSource(turn,2)), []);
  turn.evidence[0].version_id = "other";
  assert.equal(sentenceSource(turn,1),null);
});

/** 组合表格只能高亮原单元格，不能高亮程序合成标点。 */
test("表格多个区间和旧版回退", () => {
  const page = {version_id:"v", number:1, text:"标题：属性／具体值"};
  const ref = {page_start:1, page_end:1, version_id:"v", text:"标题｜具体值", source_spans:[
    {page:1, page_start:0, page_end:2, chunk_start:0, chunk_end:2},
    {page:1, page_start:6, page_end:9, chunk_start:3, chunk_end:6},
  ]};
  assert.deepEqual(sourceRanges(page,ref),[[0,2],[6,9]]);
  assert.deepEqual(sourceRanges(page,{...ref,text:"具体值",source_spans:[]}),[[6,9]]);
});

/** 响应按字节拆开后中文和分项数据都应完整。 */
test("分项事件跨字节传输", async () => {
  const bytes = new TextEncoder().encode('event: delta\ndata: {"claim":0,"text":"证据","citations":[1]}\n\nevent: done\ndata: {"refused":false}\n\n');
  const stream = new ReadableStream({
    /** 模拟网络分包。 */
    start(controller) {
      for (const b of bytes) controller.enqueue(new Uint8Array([b]));
      controller.close();
    }
  });
  const received=[];
  await readEventStream(new Response(stream), (type,data) => received.push([type,data]));
  assert.deepEqual(received,[["delta",{claim:0,text:"证据",citations:[1]}],["done",{refused:false}]]);
});
