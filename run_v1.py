"""NovelWriter V1 Reborn 独立 CLI 入口（零 PyQt5 依赖）。

用法示例：
  python run_v1.py --benchmark
  python run_v1.py --prompt "深夜雨天..." --segments 2 --target-words 3000 --out-json output/out.json --out-txt output/out.txt
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
import yaml

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.context_blocks import ContextBlockManager
from core.llm_client import LLMClient
from core.pipeline import NovelPipeline, PipelineConfig
from core.prose_linter import LinterConfig

BENCHMARK_USER_PROMPT = (
    "情节：深夜雨天，苏晚带着一只指针逆着走、表盘裂了的怀表闯进林澈快打烊的钟表店，"
    "要求他在凌晨三点前修好，否则整条街的时间会陷入一小时死循环。"
    "林澈一开始嫌麻烦拒绝，却在触碰怀表时看到了三分钟后玻璃橱窗被砸碎的预知画面，被迫接单，"
    "两人在修表过程中发现追踪者已经到了门外。\n"
    "硬约束：分成 2 个细纲段落，总字数约 2500~3500 字（每段约 1500 字）；"
    "禁用「指尖泛白」「心头一震」「这不是……而是……」「拉开了……的序幕」；"
    "禁止段落总结或说教。"
)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_v1.py",
        description="NovelWriter V1 Reborn - 返璞归真积木块 + Tool Calling 细纲 + Prose-as-Code 微创手术 CLI",
    )
    parser.add_argument("--benchmark", action="store_true", help="运行标准都市奇幻轻小说 Live Benchmark")
    parser.add_argument("--list-models", action="store_true", help="列出配置文件中的推荐模型清单并退出")
    parser.add_argument("--model", type=str, default=None, help="覆盖 .env 默认模型（如 claude-opus-4-6 / kimi-k3.2-flash）")
    parser.add_argument("--blocks-dir", default=str(ROOT_DIR / "workspace" / "blocks"), help="积木块目录")
    parser.add_argument("--enable", nargs="*", help="仅启用指定名称的积木块")
    parser.add_argument("--disable", nargs="*", help="禁用指定名称的积木块")
    parser.add_argument("--prompt", type=str, help="创作需求文本")
    parser.add_argument("--prompt-file", type=str, help="从文件读取创作需求")
    parser.add_argument("--segments", type=int, default=2, help="细纲段落数（默认 2）")
    parser.add_argument("--target-words", type=int, default=3000, help="总目标字数（默认 3000）")
    parser.add_argument("--ban", nargs="*", default=[], help="额外自定义禁词列表")
    parser.add_argument("--max-surgery-rounds", type=int, default=2, help="最大微创手术轮数（上限 2）")
    parser.add_argument("--out-json", type=str, default=str(ROOT_DIR / "output" / "result_v1.json"), help="JSON 报告路径")
    parser.add_argument("--out-txt", type=str, default=str(ROOT_DIR / "output" / "result_v1.txt"), help="纯正文输出路径")
    parser.add_argument("--quiet", action="store_true", help="静默模式，不流式打印正文")
    return parser


def main(argv: list[str] | None = None) -> int:
    # Windows 控制台尽量避免 GBK 编码报错
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    args = build_arg_parser().parse_args(argv)

    if args.list_models:
        cfg_path = ROOT_DIR / "config" / "api_config.yaml"
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
        models = data.get("recommended_models", [])
        print("推荐模型列表（可在 --model 或 .env 中使用）：")
        for m in models:
            print(f"  - {m['id']:22s} [{m.get('role', 'all'):15s}] {m.get('label', '')}")
        return 0

    block_manager = ContextBlockManager(args.blocks_dir)
    if args.enable:
        block_manager.set_enabled(args.enable)
    if args.disable:
        for name in args.disable:
            block_manager.disable(name)

    if args.benchmark:
        prompt = BENCHMARK_USER_PROMPT
        out_json = Path(ROOT_DIR / "output" / "benchmark_v1.json")
        out_txt = Path(ROOT_DIR / "output" / "benchmark_v1.txt")
        linter_cfg = LinterConfig(
            custom_banned_words=list(args.ban),
            ignore_repeat_terms=["林澈", "苏晚"],
            character_typos={
                "林测": "林澈",
                "林彻": "林澈",
                "苏挽": "苏晚",
                "苏碗": "苏晚",
            },
        )
        segment_count = 2
        total_words = 3000
    else:
        if args.prompt_file:
            prompt = Path(args.prompt_file).read_text(encoding="utf-8")
        elif args.prompt:
            prompt = args.prompt
        else:
            print("错误: 请通过 --benchmark、--prompt 或 --prompt-file 指定创作需求。", file=sys.stderr)
            return 2
        out_json = Path(args.out_json)
        out_txt = Path(args.out_txt)
        linter_cfg = LinterConfig(custom_banned_words=list(args.ban))
        segment_count = args.segments
        total_words = args.target_words

    llm = LLMClient(model=args.model, env_path=ROOT_DIR / ".env")
    cfg = PipelineConfig(
        segment_count=segment_count,
        total_target_words=total_words,
        max_surgery_rounds=args.max_surgery_rounds,
        linter_config=linter_cfg,
    )
    pipeline = NovelPipeline(llm, block_manager, cfg)

    summary = block_manager.get_summary()
    print(
        f"[V1 Reborn] 模型={llm.model} | 已启用积木块={summary['enabled_blocks']} "
        f"(估算 {summary['enabled_token_estimate']} tokens)"
    )

    def on_stage(stage: str) -> None:
        print(f"\n>>> 进入阶段: {stage}", flush=True)

    def on_chunk(seg_idx: int, chunk: str) -> None:
        if not args.quiet:
            print(chunk, end="", flush=True)

    result = pipeline.run(
        prompt,
        on_stage=on_stage,
        on_stream_chunk=on_chunk,
    )
    result.save(out_json, out_txt)

    m = result.llm_metrics
    print("\n\n================ 运行摘要 ================")
    print(f"章节标题: {result.chapter_title}")
    print(f"总耗时: {result.total_elapsed_sec}s | LLM总调用: {m['total_calls']} 次")
    print(
        f"总 Token: prompt={m['total_prompt_tokens']}, completion={m['total_completion_tokens']}, "
        f"total={m['total_tokens']} (含估算调用 {m['estimated_calls']} 次)"
    )
    for st, info in m["by_stage"].items():
        print(
            f"  - [{st}] calls={info['calls']}, elapsed={info['elapsed_sec']}s, "
            f"tokens={info['prompt_tokens']}+{info['completion_tokens']}={info['total_tokens']}"
        )
    print(f"字数变化: 初稿 {result.draft_char_count} 字 -> 终稿 {result.final_char_count} 字")
    print(
        f"Lint 变化: 手术前 {result.surgery.before_report.total_count} 项 -> "
        f"手术后 {result.surgery.after_report.total_count} 项 "
        f"(执行轮数={result.surgery.rounds_executed}, 触发回滚={result.surgery.rolled_back_any})"
    )
    print(f"已保存报告: {out_json}")
    print(f"已保存正文: {out_txt}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
