/** 解析 fetch 响应中的 text/event-stream：按空行分隔事件，data 为单行 JSON。 */

/** 解码一个事件块并回调 (事件名, 数据)。 */
function dispatch(block, onEvent) {
  let event = "message";
  const data = [];
  for (const line of block.split("\n")) {
    if (!line || line.startsWith(":")) continue;
    const colon = line.indexOf(":");
    const field = colon < 0 ? line : line.slice(0, colon);
    let value = colon < 0 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
  }
  if (data.length) onEvent(event, JSON.parse(data.join("\n")));
}

/** 逐块读取响应体；回调抛出的异常会中止读取并向上传递。 */
export async function readEventStream(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer = (buffer + decoder.decode(value, { stream: true })).replace(
        /\r\n/g,
        "\n",
      );
      let index;
      while ((index = buffer.indexOf("\n\n")) >= 0) {
        const block = buffer.slice(0, index);
        buffer = buffer.slice(index + 2);
        dispatch(block, onEvent);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) dispatch(buffer, onEvent);
  } catch (error) {
    reader.cancel().catch(() => {});
    throw error;
  }
}
