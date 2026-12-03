"""Backfill de `score_mes_fonte` a partir de `mencao` (ver `app/comandos/
reagregar_score_mes_fonte.py`).

POR QUE ESTE TESTE É "POR INSPEÇÃO" E NÃO EXECUTA O COMANDO: `executar()` abre
a própria sessão por `obter_fabrica_de_sessao()`, que lê `BANCO_URL` — o banco
de DESENVOLVIMENTO, não `BANCO_URL_TESTE` que a suíte usa. Um teste que
chamasse `executar()` apagaria/regravaria `score_mes_fonte` de verdade. Mesmo
convenção de `tests/test_niveis_da_mencao.py::test_o_backfill_nao_tem_regra_propria`.

A IDEMPOTÊNCIA FOI VERIFICADA À MÃO, no banco local, pra clipei/2026-01:
apagadas as 6 linhas de `score_mes_fonte`, `--simular` relatou "15 menções
lidas, 6 linhas" sem gravar nada, e a execução real recriou as mesmas 6 linhas
(mesmos `mencoes`/`soma_log`/`soma_engajamento`/`soma_cargo` de antes do apagão).
"""

from __future__ import annotations

import inspect


def test_nao_reinventa_a_soma() -> None:
    """Ele CHAMA `somar()`; não reimplementa a régua de pesos em SQL/Python solto.

    `somar()` já encapsula `peso_do_engajamento`/`peso_do_cargo` — reescrever o
    cálculo aqui seria a segunda definição da régua, livre para divergir da
    primeira (mesmo risco que o comentário de `dominio/ingestao_score.somar`
    adverte).
    """
    from app.comandos import reagregar_score_mes_fonte as comando

    fonte = inspect.getsource(comando)
    assert "somar(" in fonte
    assert "peso_do_engajamento" not in fonte and "peso_do_cargo" not in fonte, (
        "o comando passou a calcular peso por conta própria — isso duplica a "
        "régua de `dominio/score.py` em vez de reusar `somar()`."
    )


def test_apaga_antes_de_regravar() -> None:
    """Sem o `delete` antes do `add_all`, rodar duas vezes duplicaria as linhas.

    É o mesmo padrão defensivo de `ingerir_mencoes.regravar` (que apaga
    `ScoreMesFonte` do(s) mês(es) alvo antes de inserir): necessário aqui porque
    `score_mes_fonte` não tem upsert, e o comando pode ser rodado mais de uma
    vez sobre o mesmo mês/fonte (ex: depois de uma correção de cadastro).
    """
    from app.comandos import reagregar_score_mes_fonte as comando

    fonte = inspect.getsource(comando.executar)
    posicao_delete = fonte.index("delete(ScoreMesFonte)")
    posicao_add_all = fonte.index("sessao.add_all(")
    assert posicao_delete < posicao_add_all, (
        "o `delete(ScoreMesFonte)` tem de vir ANTES do `add_all` — na ordem "
        "atual, rodar o comando duas vezes duplicaria o agregado em vez de "
        "substituí-lo."
    )


def test_simular_nao_grava() -> None:
    """`--simular` só pode contar — nunca passar pelo `delete`/`add_all`."""
    from app.comandos import reagregar_score_mes_fonte as comando

    fonte = inspect.getsource(comando.executar)
    trecho = fonte[fonte.index("if simular:") : fonte.index("delete(ScoreMesFonte)")]
    assert "continue" in trecho, (
        "o modo `--simular` parou de pular a gravação antes do `delete`/"
        "`add_all` — ele existe pra conferir sem efeito colateral."
    )
