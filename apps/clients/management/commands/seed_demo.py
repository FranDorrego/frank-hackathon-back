import os
import secrets

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand

from apps.advisors.models import Advisor
from apps.clients.models import Client, Contract
from apps.rag.client import RagError
from apps.rag.services import ensure_client_rag, ingest_contract
from seed.demo import ADVISORS, CLIENTS, INSURER, POLICY_DIR, markdown_to_pdf


class Command(BaseCommand):
    help = "Create (idempotently) the fictitious demo advisors, clients, contracts and their RAGs."

    def add_arguments(self, parser):
        parser.add_argument("--reingest", action="store_true", help="Upload the contracts again")
        parser.add_argument("--no-rag", action="store_true", help="Skip RAG creation/ingestion")
        parser.add_argument("--format", default="pdf", choices=["pdf", "md"])

    def handle(self, *args, **opts):
        User = get_user_model()
        public_pw = os.environ.get("DEMO_ADVISOR_PASSWORD", "demo-frank-2026")
        for spec in ADVISORS:
            user, created = User.objects.get_or_create(username=spec["username"], defaults={"email": spec["email"]})
            if created or spec["public"]:
                user.set_password(public_pw if spec["public"] else os.environ.get("DEMO_ADVISOR2_PASSWORD") or secrets.token_urlsafe(18))
                user.save()
            Advisor.objects.update_or_create(user=user, defaults={"name": spec["name"], "email": spec["email"], "language": spec["language"]})

        for spec in CLIENTS:
            advisor = Advisor.objects.get(user__username=spec["advisor"])
            client, _ = Client.objects.update_or_create(
                phone=spec["phone"],
                defaults={"advisor": advisor, "name": spec["name"], "language": spec["language"], "is_demo": True, "demo_blurb": spec["blurb"]},
            )
            c = spec["contract"]
            contract = client.contracts.filter(policy_number=c["policy_number"]).first()
            md = (POLICY_DIR / c["file"]).read_text()
            if contract is None or opts["reingest"]:
                if contract:
                    contract.delete()
                base = c["file"].rsplit(".", 1)[0]
                if opts["format"] == "pdf":
                    content, name = markdown_to_pdf(md), f"{base}.pdf"
                else:
                    content, name = md.encode(), c["file"]
                contract = Contract(client=client, type=c["type"], policy_number=c["policy_number"], insurer_name=INSURER)
                contract.file.save(name, ContentFile(content), save=True)
            if not opts["no_rag"] and (contract.ingest_status != "ready" or opts["reingest"]):
                try:
                    ensure_client_rag(client)
                except RagError as exc:
                    self.stdout.write(self.style.WARNING(f"RAG not available for {client.name}: {exc}"))
                    continue
                self.stdout.write(f"ingesting {contract.policy_number} for {client.name}...")
                ingest_contract(contract)
                contract.refresh_from_db()
            self.stdout.write(self.style.SUCCESS(f"{client.name}: contract {contract.policy_number} ingest={contract.ingest_status}"))
