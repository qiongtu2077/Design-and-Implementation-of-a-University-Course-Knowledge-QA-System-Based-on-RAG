# Ollama GPU问题定位、修复与验证

## 检查结论

2026年11月14日，最初的 Ollama 0.24 因 DLL 依赖加载失败而退回CPU，诊断时曾通过项目内同版本依赖恢复CUDA。在验收期间，本机现有服务已于22:18启动为Ollama 0.40.16，并通过Vulkan识别RTX 4060。最终项目直接连接这个已运行的新版11434服务；嵌入与生成均实测100% GPU，不再运行独立旧版实例。

## 具体报错

21:53 的直接 runner `/info` 探测返回空设备数组，并输出：

```text
dl_load_library unable to load library .../ggml-cpu-alderlake.dll: 找不到指定的模块。
dl_load_library unable to load library .../cuda_v12/ggml-cuda.dll: 找不到指定的模块。
```

此前服务启动日志显示：

```text
inference compute id=cpu library=cpu
vram-based default context total_vram="0 B"
```

`ollama ps` 当时将 BGE-M3 和 Qwen2.5:3b 均标记为100% CPU。首次16片段嵌入批次发生 `httpx.ReadTimeout: timed out`；该超时是CPU运行与处理开销引发的下游失败，不是GPU识别失败的根因。

## 报错翻译

`unable to load library`：无法加载动态库。“找不到指定的模块”包括该动态库依赖的其他 DLL，而非只表示被点名的 DLL 文件不存在。`0 B` 表示该次设备发现没有获得可用 GPU 显存。`ReadTimeout` 表示模型接口没有在规定时间内返回。

## 原因定位

1. `nvidia-smi` 能识别 RTX 4060 Laptop，驱动版本595.97。
2. RAGQA环境下直接调用 CUDA Driver API，`cuInit(0)=0`、`cuDeviceGetCount=1`；说明驱动能够初始化并发现设备。
3. 通过显式 DLL 目录加载同一 CUDA 后端成功，原始 Ollama runner 直接 `/info` 则加载失败；问题位于动态依赖的搜索与加载路径。
4. 用 `objdump -p` 查看导入依赖。CPU后端依赖 `ggml-base.dll`；CUDA后端依赖 `ggml-base.dll`、`cudart64_12.dll`、`cublas64_12.dll`、`nvcuda.dll` 等，cuBLAS继续依赖其配套库。
5. 仅将同版本 `ggml-base.dll` 放入项目运行时的可执行目录后，CPU扩展后端开始正常加载，CUDA仍失败。进一步提供同版本CUDA runtime与cuBLAS依赖后，CUDA后端成功加载并发现显卡。这一逐步验证确认了具体依赖加载问题。
6. 冷启动复验发现原安装的可执行文件和DLL已更换为0.40.16，旧项目诊断进程仍是0.24，混用新版库后再次加载失败。最终停止旧实例，直接接入已识别Vulkan GPU的0.40.16服务，避免版本混用。

未修改驱动、系统注册表、系统VC运行库或原Ollama安装文件。没有将显卡型号或驱动不支持作为原因。

## 已排除项

- GPU不存在：CUDA Driver API与nvidia-smi均发现设备。
- 模型不存在：Ollama模型清单、实际加载和生成均已验证。
- 单纯设置 `num_gpu` 即可解决：当设备发现为空时，分配层数不能修复DLL加载失败。
- 原文件本身不存在：相关DLL均在安装目录，显式加载及修复后的探测成功。
- 需要重装驱动：在保持驱动不变的情况下已经恢复GPU推理。

## 修改与复现步骤

最终配置为 `RAGQA_OLLAMA_URL=http://127.0.0.1:11434`，连接本机已打开的Ollama 0.40.16。服务日志明确返回 `library=Vulkan`、`description="NVIDIA GeForce RTX 4060 Laptop GPU"`。Vulkan承担GPU推理，不使用旧诊断实例的CPU后端。

先前独立旧运行时及启动逻辑已从正式代码移除，11435诊断进程已停止。模型文件继续复用现有Ollama存储。无需再次准备或启动另一套Ollama。

```powershell
# 已打开Ollama后，直接启动Web工作台
.\scripts\Start.ps1
```

关闭Web服务不关闭用户已有Ollama。升级模型服务后，应通过运行状态页和 `ollama ps` 再次检查设备，而不是仅根据程序是否启动判断GPU可用性。

## 验证方式

修复后的探测日志返回：

```text
ggml_cuda_init: found 1 CUDA devices
Device 0: NVIDIA GeForce RTX 4060 Laptop GPU, compute capability 8.9
inference compute library=CUDA description="NVIDIA GeForce RTX 4060 Laptop GPU"
total="8.0 GiB"
```

21:56实际模型调用后的结果：

```text
qwen2.5:3b       2.5 GB    100% GPU    8192
bge-m3:latest    1.2 GB    100% GPU    2048
```

当时nvidia-smi显示总显存占用约4981 MiB；首次嵌入3.10秒、首次短句生成5.80秒，均包含模型加载，不是长问答响应时间。

```powershell
$env:OLLAMA_HOST='127.0.0.1:11434'
ollama ps
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv
```

网页“运行状态”读取 `/api/ps` 的实际 `size_vram/size`，展示每个已加载模型的GPU比例。安装模型与模型已使用GPU是两个不同状态。

## 重复运算处理

嵌入缓存使用模型实际digest与文本SHA256构成键，保存float32向量。重复问题、重复资料片段和实验组复用相同向量，未命中的嵌入由GPU执行。模型更新后需要重启服务重新读取digest。

BM25按课程、分块策略及有效片段集合缓存分词索引，资料发布与删除时清理；RRF排名融合和Qdrant Local查找使用CPU处理小规模排序与业务数据，不重复运行神经网络。生成模型在GPU上执行回答生成。
