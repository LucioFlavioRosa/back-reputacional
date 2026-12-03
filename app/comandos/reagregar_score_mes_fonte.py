"""Refaz o agregado de `score_mes_fonte` a partir do que já está em `mencao`.

    python -m app.comandos.reagregar_score_mes_fonte --fonte clipei --mes 2026-01 [--simular]

BACKFILL PONTUAL, não rotina de dia a dia: a ingestão mensal (`ingerir_mencoes.
regravar`) já grava `mencao` e `score_mes_fonte` juntos, na mesma transação —
ver o comentário "O AGREGADO SE REFAZ AQUI" lá. Este comando existe para o caso
em que as duas tabelas ficaram FORA DE SINCRONIA: `mencao` tem as linhas do mês,
mas `score_mes_fonte` não tem o agregado correspondente (observado em produção
para clipei/2026-01 — a tela de seletor de mês, que lê só `score_mes_fonte` via
`meses_com_dado`, não oferece o mês como opção mesmo a matéria existindo).

NÃO REINVENTA A SOMA: chama `dominio.ingestao_score.somar`, a mesma função que
`regravar` usa — é o mesmo cuidado do comentário de `somar` (não duplicar a
régua de pesos em SQL). A diferença para `regravar` é só a ORIGEM das menções:
aqui vêm de uma consulta ao banco (`select(Mencao)...`), não de um arquivo
recém-lido.

IDEMPOTENTE por construção: apaga o `score_mes_fonte` do(s) mês(es)/fonte(s)
pedidos antes de regravar, igual ao `delete` de `ingerir_mencoes.regravar`
(linhas 809-813). Rodar duas vezes seguidas dá o mesmo resultado.

NÃO TOCA EM `mencao` NEM EM `MencaoNaoClassificada`: a primeira é a fonte da
verdade que este comando lê, intocada; a segunda guarda quantas linhas do
ARQUIVO original vieram sem classificação, um número que não dá para
reconstruir só com o que está em `mencao` — este backfill é sobre o seletor de
mês aparecer, não sobre esse contador.

`--simular` só conta: mostra quantas menções seriam lidas e quantas linhas de
`score_mes_fonte` sairiam delas, sem gravar nada.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date

from sqlalchemy import delete, select

from app.banco.sessao import obter_fabrica_de_sessao
from app.banco.tabelas_score import Mencao, ScoreFonte, ScoreMesFonte
from app.dominio.ingestao_score import somar


def _parsear_mes(texto: str) -> date:
    ano, mes = texto.split("-")
    return date(int(ano), int(mes), 1)


def _parsear(argv: list[str] | None) -> argparse.Namespace:
    analisador = argparse.ArgumentParser(
        prog="reagregar_score_mes_fonte",
        description="Reconstroi `score_mes_fonte` a partir de `mencao` já gravada.",
    )
    analisador.add_argument(
        "--fonte",
        action="append",
        required=True,
        dest="fontes",
        metavar="CODIGO",
        help="código de `score_fonte` (ex: clipei). Pode repetir.",
    )
    analisador.add_argument(
        "--mes",
        action="append",
        required=True,
        dest="meses",
        metavar="YYYY-MM",
        help="mês a reagregar. Pode repetir.",
    )
    analisador.add_argument(
        "--simular",
        action="store_true",
        help="só conta o que seria gravado, sem alterar o banco.",
    )
    return analisador.parse_args(argv)


def executar(
    *, fontes: list[str], meses: list[date], simular: bool = False
) -> dict[str, dict[str, int]]:
    """Por fonte: quantas menções foram lidas e quantas linhas de agregado saem delas."""
    fabrica = obter_fabrica_de_sessao()
    resultado: dict[str, dict[str, int]] = {}

    with fabrica() as sessao:
        for codigo in fontes:
            fonte = sessao.execute(
                select(ScoreFonte).where(ScoreFonte.codigo == codigo)
            ).scalar_one()

            mencoes = (
                sessao.execute(
                    select(Mencao).where(
                        Mencao.fonte_id == fonte.id, Mencao.mes.in_(meses)
                    )
                )
                .scalars()
                .all()
            )
            somas = somar(mencoes)
            resultado[codigo] = {
                "mencoes_lidas": len(mencoes),
                "linhas_agregadas": len(somas),
            }

            if simular:
                continue

            sessao.execute(
                delete(ScoreMesFonte).where(
                    ScoreMesFonte.fonte_id == fonte.id, ScoreMesFonte.mes.in_(meses)
                )
            )
            sessao.add_all(
                ScoreMesFonte(
                    fonte_id=fonte.id,
                    mes=soma.mes,
                    sentimento=soma.sentimento,
                    tier=soma.tier,
                    mencoes=soma.mencoes,
                    soma_log=soma.soma_log,
                    soma_engajamento=soma.soma_engajamento,
                    soma_cargo=soma.soma_cargo,
                )
                for soma in somas
            )

        if not simular:
            sessao.commit()

    return resultado


def main(argv: list[str] | None = None) -> int:
    opcoes = _parsear(argv)
    meses = [_parsear_mes(m) for m in opcoes.meses]
    resultado = executar(fontes=opcoes.fontes, meses=meses, simular=opcoes.simular)

    acao = "simulação" if opcoes.simular else "gravado"
    for codigo, contagem in resultado.items():
        print(
            f"{codigo}: {contagem['mencoes_lidas']} menções lidas, "
            f"{contagem['linhas_agregadas']} linhas de score_mes_fonte ({acao})."
        )
        if contagem["mencoes_lidas"] == 0:
            print(
                f"  aviso: nenhuma menção encontrada para {codigo} nos meses pedidos — "
                "não é gap de agregado, é falta do dado cru mesmo."
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
