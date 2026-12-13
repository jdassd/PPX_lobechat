# 工作流与网页采集

这四个入口都涉及同一批输入的连续处理。主要核对三个问题。运行前能否看清范围，失败后能否区分已完成和未完成的内容，重新运行时会不会扩大原来的选择。

| 入口 | 参照资料 | 原有差距 | 本轮实现 |
| --- | --- | --- | --- |
| 编排工作流 | Power Automate 的[步骤编辑](https://learn.microsoft.com/en-us/power-automate/desktop-flows/designer-workspace)、[变量](https://learn.microsoft.com/en-us/power-automate/desktop-flows/manage-variables)和[错误处理](https://learn.microsoft.com/en-us/power-automate/desktop-flows/errors) | 复制或挪动步骤后容易引用到不存在的结果，错误有时要等到实际运行才暴露。 | 支持复制、调序、停用、重命名和引用前序输出。修改步骤 ID 时同步替换引用。预检会指出出错步骤，执行前会按已解析的实际参数再检查。可分别决定失败、部分完成后是否继续。 |
| 自动触发器 | Power Automate 的[周期任务](https://learn.microsoft.com/en-us/power-automate/run-scheduled-tasks)和[文件系统连接器](https://learn.microsoft.com/connectors/filesystem) | 手动输入有效不代表触发时可用，目录暂时离线和规则无效也需要不同处理。 | 周期、目录监听分别保存输入。启用前用各自的输入预检，监听可按扩展名、子目录和稳定等待时间筛选。记录触发与提交结果，可单独停用、编辑或删除。 |
| 运行记录 | Power Automate 的[运行详情](https://learn.microsoft.com/en-us/power-automate/desktop-flows/monitor-run-details) | 只看整个流程的状态，很难决定从哪一步继续。 | 显示步骤、耗时、错误及产物。续跑时检查输入、依赖和可用输出，已完成的独立步骤可以保留。可筛选、导出和清理运行记录。 |
| 采集网页数据 | 八爪鱼的[列表与详情](https://helpcenter.octoparse.com/en/articles/6470985-scrape-data-from-both-listing-and-detail-pages)、[处理重复数据](https://helpcenter.octoparse.com/en/articles/6471157-why-do-i-get-so-many-duplicates)和[整理结果](https://helpcenter.octoparse.com/en/articles/6470923-lesson-3-refine-your-data) | 直接开始长任务后才发现字段为空、详情跳错或翻页重复。再次导出时还要找到原始批次。 | 先验证当前列表和详情样本。采集时复核起始页，翻页后等待列表稳定，遇到重复内容停止并保留记录。可离线选择批次、整理列、预览并导出。 |

## 从一次处理复用到下一批

1. 以图片批量压缩后合成 PDF 为例，在[任务中心](workspace.md)选择带来源的成品，生成工作流草稿。核对外部输入、压缩参数、PDF 顺序和输出目录。也可以直接在[工作流编辑器](../../gui/src/components/workflow/WorkflowTool.vue)中组装。
2. 引用完整输出时可以使用 `{{steps.compress.outputPaths}}`，前提是第一步的 ID 为 `compress`。只取第一条时使用 `{{steps.compress.outputPaths.0}}`。模板值取决于该步骤实际返回的字段。停用步骤后需要检查引用，避免依赖空结果。
3. 把本次输入和要长期保存的配置分开。保存、导入或导出模板时检查敏感字段和人工校对内容。模板包只迁移工作流定义，定时、目录监听与运行记录留在原机。普通路径、文件名、文本规则也可能出现在模板里，分享前应核对。
4. 使用周期或目录触发时，PPX 必须保持运行。监听从建立初始清单后新增或变化的文件开始。处理结果写到监听范围之外可避免反复触发。提交进队列后，在任务中心看执行结果。
5. 手动运行和自动触发都会在入队时记录步骤版本。等待期间修改了步骤，旧任务会停下并提示重新确认，避免把旧输入交给新操作。

[任务来源转换](../../api/core/task_chain.py)要求原步骤完整成功且顺序可追溯。局部重试、逐文件目标无法统一、固定遮盖区域、已截断参数和未完成步骤等情况需要回原工具复核。转换步骤会一起核对统一目标、源格式目标和每个文件的实际选择。例如，两份 PDF 中一份沿用默认的 Word，另一份指定 Excel，不能在保存时合并为同一条按扩展名生效的规则。[工作流执行](../../api/workflow.py)只接受登记过的动作，网页交互会话不能直接随模板重放。

[续跑](../../api/core/workflow_resume.py)依赖已保存的记录。例如按页拆分已有部分成品时，能把页组、源文件和成品对应起来才会跳过已完成部分。目录清理、移动重命名、已部分写出的解压和缺少明细的旧记录可能无法安全续跑。清理运行记录不会移除成品，但会失去相应的续跑依据。

上一步补跑后，下游不能直接按新的整份清单再导出一遍。逐文件处理若完整接收上一步的 `outputPaths`，可用输入与输出的路径、大小、修改时间及逐项明细核对已完成部分。需要依赖其他变动参数、旧记录无法对应、外部素材或逐文件目标无法确认时，已有输出的步骤会提示人工核对。可在运行记录打开关联任务，查看已生成文件，再到原工具选择剩余项。

一次续跑在中途再次停止时，仍可沿上一次运行查找已完成的独立步骤。清理预览会提示有多少条保留记录直接引用即将删除的批次。若核对所需的前次记录缺失，需回到工作流重新发起。任务中心保留运行标识和结果文件，步骤内容由工作流历史保存，避免重复保存整份执行上下文。

## 从样本到成品表

- 验证最多显示当前页 10 条样本，不执行翻页和持久化导出。列表和已启用的详情列要有不同的名称，进入详情的列应选「链接地址」。起始页、已选字段或列表发生变化时应重新验证。
- [翻页检查](../../api/core/web_pages.py)使用网址、选择范围、列配置、行数和部分行内容，较长的列表额外抽取中段和尾部。新列表需连续两次读取一致。抽样不能证明每一行均未改变，动态内容、虚拟列表或只改变未抽中行的网页仍需人工确认。
- [采集记录](../../api/webauto.py)保存在本机。新批次单独保存摘要，查看列表无需装入每一批的完整数据。旧批次逐条兼容读取。翻页前保存当前进度，有有效记录时才能续采。若原页、登录状态或详情入口已变化，应重新核对。导出本机记录不需要保持采集窗口开启。
- [预览和导出](../../api/core/web_tables.py)使用同一组列与过滤条件，对照 Power Query 的[选列](https://learn.microsoft.com/en-us/power-query/choose-remove-columns)、[列分析](https://learn.microsoft.com/en-us/power-query/data-profiling-tools)和[重复行处理](https://learn.microsoft.com/en-us/power-query/working-with-duplicates)。按选定列做文本筛选，可去首尾空白、删空行，再按一列或多列组合去重。去重区分大小写，保留第一行。预览按页显示，行数和空值统计按全部处理结果计算。
- 支持 Excel、Word、CSV 和 JSON。Excel 按文本写入，含前导零的编号保持原文。CSV 对可能被表格程序当作公式的内容加单引号前缀。需要逐字保留此类数据时使用 JSON。编辑导出视图不会改写原始批次。
