import json

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Ask every demo client's RAG for every other client's canary (uses the configured RAG backend)."

    def handle(self, *args, **opts):
        import sys
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "evals"))
        from run_evals import isolation_results  # noqa: E402

        results = isolation_results()
        leaks = [r for r in results if r.get("leaked")]
        self.stdout.write(json.dumps(results, ensure_ascii=False, indent=2))
        if leaks:
            raise SystemExit(f"ISOLATION FAILED: {len(leaks)} leaks")
        self.stdout.write(self.style.SUCCESS("isolation OK: no canary leaked"))
