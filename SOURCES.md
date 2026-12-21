# 来源与授权说明（SOURCES & RIGHTS）

> 对应验收第 5 条「附来源与授权说明」。本文件说明：代码、数据、素材各自从哪来、谁拥有、以什么许可交付、是否覆盖 AI 训练与评测、能否改写加工。

## 1. 结论（先看这里）

- **代码**：`workspace/`（初始 Flask 单体）、`solution/`（参考解）、`verifier/`（判分器与隐藏数据集生成器）、`evidence/` 脚本均为**本项目原创**，无第三方代码拷贝；以 **MIT License** 发布（见 `LICENSE`），允许使用、修改、再分发、商用与 AI 训练/评测。
- **数据**：全部为**合成数据**（fictional），不含真实生产数据、真实交易、真实个人信息或有效凭证；以 **CC0 1.0** 发布，允许任意使用与改写。
- **素材**：无图片、无音频、无视频、无字体文件、无第三方数据集；页面样式为本项目手写 CSS；无外部 CDN 资源。
- **第三方依赖**：全部为公开开源包，仅在运行/测试时按各自许可证使用，未修改其源码，未打包进仓库；清单见第 4 节。
- **真实书名/作者**：书目中出现少量真实出版物的**书名与作者名**（如《百年孤独》/加西亚·马尔克斯、《活着》/余华），属于公开事实性书目信息，不包含正文、封面、插图或翻译文本；简介均为本项目自写的虚构一句话，不代表原书内容。如需完全规避，可在 `legacy_app/seed.py` 与 `verifier/fixtures/build_hidden_fixture.py` 中替换为任意虚构书名，判分逻辑不依赖具体书名（隐藏数据集中的书名全部为虚构）。
- **授权范围**：MIT（代码）+ CC0（数据）覆盖 **AI 模型训练与评测**，并允许**改写加工**与再分发。

## 2. 代码来源

| 目录 | 内容 | 来源 | 许可 |
| --- | --- | --- | --- |
| `workspace/legacy_app/` | 初始系统（Flask 3 + sqlite3 + Jinja2） | 本项目原创 | MIT |
| `workspace/tests/` | 旧系统回归测试（21 例） | 本项目原创 | MIT |
| `solution/app/` | 参考解（FastAPI + SQLAlchemy 2.0 + Alembic + 迁移 CLI） | 本项目原创（在 `workspace/` 上重构迁移） | MIT |
| `verifier/tests/` | 隐藏判分测试（87 例）+ 独立 oracle | 本项目原创 | MIT |
| `verifier/fixtures/` | 隐藏 legacy 数据集生成器、seed 副本 | 本项目原创 | MIT + CC0 |
| `evidence/` | 负例生成器、变异复核脚本与实跑输出 | 本项目原创 | MIT |

参考解与初始工程共享业务规则，但为独立实现：`solution/app/` 不 import `legacy_app`，数据访问层由原生 `sqlite3` 迁移为 SQLAlchemy 2.0，路由由 Flask 迁移为 FastAPI，表结构由 `alembic` 管理。

## 3. 数据来源（全部合成）

| 数据 | 生成方式 | 是否真实 | 说明 |
| --- | --- | --- | --- |
| `workspace/data/legacy.sqlite` | `workspace/scripts/seed_legacy.py`（确定性种子） | 否 | 24 本书、6 会员、5 优惠券、10 订单、16 行订单明细、17 条库存流水；固定时间 2026-01~03 |
| 隐藏 legacy 数据集 | `verifier/fixtures/build_hidden_fixture.py`（确定性生成，判分时生成到临时目录） | 否 | 18 本书、8 会员、6 优惠券、15 订单、22 行明细、24 条流水；含下架/缺货/旧价快照/跨 UTC 日/退款/已支付取消等边界 |
| 会员账号与密码 | `seed.py` / `build_hidden_fixture.py` 内置 | 否 | `*.test` / `*.hidden.test` 保留域名；密码为合成测试口令，仅用于本地演示与判分 |
| 手机号、地址、收货人 | 生成器内置 | 否 | `1380000000x` / `1390000xxxx` 号段；地址为虚构路名 |
| ISBN | 生成器内置 | 否 | `978-0-000000-00x` / `978-9-000000-00x` 形式的占位号，不对应真实出版物 |
| 订单、库存、积分、流水 | 生成器按业务规则计算并落库 | 否 | 无任何真实交易或用户行为数据 |

**未使用**任何真实客户数据、生产库导出、公开数据集、爬取内容或第三方素材包；**不含**有效凭证（所有 token/密码均为本地合成演示值，`ADMIN_TOKEN` 默认 `dev-admin-token`，仅用于本地测试）。

## 4. 第三方依赖（运行时 / 测试，均为开源）

| 包 | 版本（实测） | 许可 | 用途 | 链接 |
| --- | --- | --- | --- | --- |
| FastAPI | 0.141.1 | MIT | 参考解 Web 框架 | https://github.com/fastapi/fastapi |
| Starlette | 1.6.0 | BSD-3-Clause | FastAPI 依赖（ASGI） | https://github.com/encode/starlette |
| Uvicorn | 0.34.0 | BSD-3-Clause | ASGI 服务器 | https://github.com/encode/uvicorn |
| SQLAlchemy | 2.1.9 | MIT | ORM / 查询 / 事务 | https://github.com/sqlalchemy/sqlalchemy |
| Alembic | 1.20.1 | MIT | 数据库迁移 | https://github.com/sqlalchemy/alembic |
| Pydantic | 2.13.5 | MIT | 数据校验（FastAPI 依赖） | https://github.com/pydantic/pydantic |
| Jinja2 | 3.1.6 | BSD-3-Clause | 服务端模板 | https://github.com/pallets/jinja |
| Flask | 3.1.3 | BSD-3-Clause | **仅初始系统**（`workspace/legacy_app`）使用；参考解与判分运行时不依赖 | https://github.com/pallets/flask |
| httpx | 0.28.1 | BSD-3-Clause | 判分器 HTTP 客户端 | https://github.com/encode/httpx |
| pytest | 9.2.0 | MIT | 测试运行器 | https://github.com/pytest-dev/pytest |
| tzdata | 2025.3 | Apache-2.0 | IANA 时区数据（`zoneinfo` 在 Windows 上必需） | https://github.com/python/tzdata |

说明：判分器不依赖 Flask；参考解 `solution/requirements.txt` 不含 Flask。Flask 仅用于运行初始系统与对照行为。

## 5. 授权范围与使用限制

- **允许**：用于 AI 模型训练、评测、基准测试、研究、教学、商业与非商业用途；允许修改、改写、二次分发；允许将 `workspace/` 作为题目、`verifier/` 作为判分器用于模型能力评估。
- **署名**：MIT 要求保留版权与许可声明；CC0 数据无署名要求（欢迎注明来源）。
- **不含**：真实商标、品牌标识、人物肖像、受版权保护的图书正文/封面/插图；本项目未使用任何此类内容。
- **合规声明**：本项目为合成基准题，不构成对任何真实书店、出版物或个人的描述；书目标题/作者名仅作事实性列举，如客户要求 100% 虚构，可按第 1 节替换（隐藏数据集已全部虚构）。

## 6. 可追溯性

- 仓库 git 历史可追溯全部文件创建与修改；
- 数据可由 `python workspace/scripts/seed_legacy.py` 与 `python verifier/fixtures/build_hidden_fixture.py` 逐字节重建（固定 seed，无随机数）；
- 证据文件（`evidence/`）记录了参考解、初始态、空提交、不完整实现、规避实现与 5 个变异体的真实运行输出，可复跑核对。
