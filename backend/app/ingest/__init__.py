"""Unlimited Task Ingestion & Continuous Execution (UTICE).

All input is chunked losslessly, persisted by chunk, processed verbatim with
line citations, and driven to completion by a persistent execution ledger.
Model context limits only affect *how* content is read, never *whether* it is
read.
"""
from __future__ import annotations
