# Archify 详细流程图

依据 TSP `4ad94c756d8b3b16c89dd9ea92bb059bb39dcabd` 的已提交源码；2026-11-30 使用 [Archify 官方 skill](https://github.com/tt-a1i/archify/blob/main/archify/SKILL.md) 3.3.2 生成。没有全局安装或修改项目依赖。JSON 是可编辑源，HTML 可交互查看源码证据，SVG 可直接嵌入文档。总体组件、存储与视图关系沿用[现有架构图](../architecture.md)和[视图依赖图](../views.md)。

## 实时行情

![实时行情时序](realtime.svg)

行情服务负责取数和写入；SSE 发版本通知，页面再通过 API 读取最新内存行。图中 API 与页面合并为消费角色，“REST 读取”是经过 FastAPI／QuoteService 的逻辑链路。final 未达行情时间边界时跳过写盘；raw 写盘失败可能继续后续处理，因此收到通知不等于所有文件成功持久化。

[交互 HTML](realtime.html) · [编辑 JSON](realtime.json) · [完整链路与配对样例](../runtime-flows.md)

## 请求复用与失败退避

![请求复用流程](shared-work.svg)

缓存命中分支立即结束；未命中请求才进入后续共享计算。成功与失败是不同分支。ttl=0 只复用在途任务；clear 后旧任务不回填；默认等待超时不取消 owner。这里是进程内复用，不是多个服务进程共享的分布式缓存。

[交互 HTML](shared-work.html) · [编辑 JSON](shared-work.json) · [缓存键、容量与失效](../cache-consistency.md)

## 分区发布与恢复

![发布与恢复流程](publication.svg)

先 publishing，再逐文件原子替换，最后 ready；读取端在有效发布期间拒绝使用。图末两步展示异常分支，不表示成功后再次 abandon。没有改文件可以恢复旧 ready；部分替换后保持拒绝读取，待安全接管换新 generation。恢复使旧缓存失效，不会撤销已替换的数据文件。

[交互 HTML](publication.html) · [编辑 JSON](publication.json) · [故障矩阵](../cache-consistency.md)

三图均通过 Archify validate、deliver、严格 check 与真实 Chrome browser-check；已检查截图的标签与箭头。可移植结果摘要见 [verification.json](verification.json)。完整工具回执包含本机路径，保留在仓库外，不纳入调研资料。重生成时从仓库根目录运行 skill 的 `finalize sequence <JSON> <HTML> --repo-root . --quality showcase --json`，然后 `export-svg.mjs` 导出新 SVG；保留已有回执时给新验证指定独立 out-dir。
