# 双室共听一拍

沿用 README.md 的冻结、开场、领取和现场入口。甲、乙各在不同现场库领取一个单稿场，使用不同会话号。仍用原格式表示声音和停顿。按类别和完整载荷比较可闻值。每个会话至多办成一次共听，允许在放弃并核回后换号再试。本功能沿用原业务中的实播定义，甲提交一个对外播放拍即发生一次实播，乙的核回只记已听。

## 值班请求

值班调用者在两个信任的本机服务间转送原件。下表的成功响应均为 200。`joint_id` 由值班员为每次尝试指定，在参与两端分别唯一。`a_sequence` 和 `b_sequence` 是从 1 开始的整场拍序，可不同。`origin.beat` 仍是段内拍号。

| 送往 | 调用 | JSON 请求 | 成功返回 |
| --- | --- | --- | --- |
| 乙 | `POST /joint/offer` | `joint_id`、`a_session_id`、`a_sequence`、`b_session_id`、`b_sequence` | 暂交件，含这五项及乙拍的 `b_audio`、`b_origin` |
| 甲 | `POST /joint/resolve` | `offer` 为原暂交件，`action` 为 `play` 或 `release` | 原结局，含 `offer`、`status`、`receipt` |
| 甲 | `GET /joint/outcome/{joint_id}` | 无 | 同一个原结局，未知或未裁决为 404 |
| 乙 | `POST /joint/settle` | `outcome` 为甲端原结局 | 本次已核回的原结局 |

原结局的 `status` 为 `played` 或 `released`。实播首执 `receipt` 含 `joint_id`、甲 `session_id`、甲 `sequence`、实际 `audio` 和甲 `origin`。放弃时 `receipt` 为 `null`。出处使用原格式，含 `script_id`、`section_id` 和 `beat`。

暂交须对应乙当前的下一拍，乙未核回时该场 `/advance` 和 `/close` 返回 409，进度及实播保持原状。乙同一时刻只有一笔未核回暂交。甲的普通推进不因乙暂交而暂停。乙断联时，甲可以用原暂交件完成裁决。甲普通推进越过预期拍，即使下一拍同声，旧 play 仍返回 409。可闻值不同也返回 409。失败的 play 不出声、不产生终局，随后仍可办理 release。一次暂交只允许一个终局，先办成 release 后，迟到的 play 即使拍位和声音仍吻合也返回 409。先办成 play 后，release 返回 409。两种裁决中的普通推进与冲突均以甲端办理顺序为准。

乙只为匹配原暂交的结局核回，播成时该拍计入乙的已听前缀，后续推进从下一拍开始。放弃时本场进度不变。放弃已核回后，同一乙拍可以单播，也可以换新号再试。旧核回的重投只复领该次结果，不解除新暂交。暂交、裁决、核回各自的原号同参重投返回原结果，即使已重开或已经向后推进。同号更改有效参数、错配结局或另号竞争乙当前暂交返回 409，原状态保持。请求结构错误返回 400。查询无实播或核回副作用。

两场沿用 `/heard`、`/close` 和 `/lookup/{record_id}`。共听拍在各自 `beats` 中保留本场 `sequence`、`audio` 与 `origin`，并带相同的 `joint_receipt`。`performed_here` 在甲的这一行是 `true`，在乙的这一行是 `false`。其余拍沿用原行结构。乙核回前保持原已听前缀，核回后的 `played_count` 包含这一本场拍位。结案须已听全场，按原结案号读回固定资料。普通场与旧结案沿用原响应。

## 样例与运行

甲稿是同段的 `BBBB`、`AAAA`，乙稿在另一个段落中只有 `AAAA`。甲先正常播完第 1 拍。把实际领取的会话号填入 `{"joint_id":"share","a_session_id":"甲实际会话号","a_sequence":2,"b_session_id":"乙实际会话号","b_sequence":1}`，送给乙。把返回的完整暂交件放入送甲的 `offer`，请求 `action` 为 `play`。若甲成功后的回包丢失，可在甲重开后按 `share` 查询，再把原结局装入 `{"outcome": 原结局}` 送乙。最终甲案第 2 拍与乙案第 1 拍引用同一首执，甲案记甲稿段内第 2 拍，乙案记乙稿段内第 1 拍。

`python3 -B joint_fixture.py control` 通过原接口对照两间房各播一拍时的两案，使用独立临时库及真实 HTTP。`python3 -B joint_fixture.py joint` 是功能完成后的业务核验。它另走放弃先成立、旧 play 后到的链路，并核对不同载荷与两次明确停顿。扣答夹具先核对 HTTP 成功，再让值班脚本丢弃回包。任一断言失败会退出非零。

继续使用 `.pointwise-runtime.json`。保留现有版本、类型和按参数数组执行的约定。让 `verify` 跑原回归和共听核验，让 `demo` 展示一声两案以及放弃后旧命令退回的实际结果。原 `python3 -B exhibit.py demo` 仍可单独运行。
