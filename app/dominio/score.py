"""O Índice de Saúde Reputacional — as fórmulas, sem banco e sem HTTP.

Especificação: `docs/handoff/SCORE.md` §1 a §3. A referência executável é a
classe `Component` de `docs/handoff/Score Executivo Aegea.dc.html`; o que está
aqui reproduz as mesmas contas.

O ÍNDICE EM TRÊS LINHAS
-----------------------
    NS    = (positivo − negativo) / (positivo + neutro + negativo)
    score = round((NS + 1) / 2 × 100)
    ISR   = round(Σ score_lente × peso_lente / Σ peso_lente)

O QUE MUDA ENTRE UMA LEITURA E OUTRA É O PESO DE CADA MENÇÃO, e é isso que a
Calibração ajusta: uma matéria em veículo Muito Relevante pode valer 10 ou 1;
um post pode valer 1, o log do seu engajamento, o engajamento cru ou o cargo
de quem o escreveu. Nada disso muda a fórmula — muda o que se soma antes dela.

POR QUE ESTE MÓDULO NÃO TOCA NO BANCO. O índice é a única coisa do produto que
alguém vai querer conferir na mão, número por número, contra uma planilha. Uma
função pura se testa contra o valor esperado sem montar nada — e é assim que o
critério de aceite do §7 ("com os dados de junho, ISR ≈ 58") vira teste.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum

from app.dominio.erros import RegraViolada


class Sentimento(StrEnum):
    POSITIVO = "pos"
    NEUTRO = "neu"
    NEGATIVO = "neg"


class Tier(StrEnum):
    """A relevância do veículo, na escala da Clipei."""

    MUITO_RELEVANTE = "muito_relevante"
    RELEVANTE = "relevante"
    MENOS_RELEVANTE = "menos_relevante"
    #: A fonte não tem tier — redes sociais, canais próprios, CRM.
    SEM = ""


#: A ESCALA DA CLIPEI → A RELEVÂNCIA DO CADASTRO.
#:
#: SÃO AS DUAS PONTAS DA MESMA COISA, com nomes diferentes: o fornecedor diz
#: "muito relevante" e o cadastro da plataforma diz "Tier 1". A correspondência
#: já estava escrita em dois lugares, mas só como RÓTULO para a tela
#: (`api/lentes.py` e `ler_sinais_da_lente.py`, os dois com
#: `"muito_relevante": "Tier 1"`). Esta é a numérica, que é a que o banco aceita.
#:
#: O VALOR É O `relevancia.id`, e isso é seguro por construção: a tabela não tem
#: sequência própria de propósito — "1, 2 e 3 já são os códigos estáveis", como
#: `NO_BANCO` documenta. Então o número aqui não é um id de ambiente: é o tier.
#:
#: `Tier.SEM` NÃO ENTRA. Rede social e canal próprio não têm tier, e inventar um
#: para eles afirmaria sobre o veículo o que o fornecedor não disse.
RELEVANCIA_DO_TIER: dict[str, int] = {
    Tier.MUITO_RELEVANTE: 1,
    Tier.RELEVANTE: 2,
    Tier.MENOS_RELEVANTE: 3,
}

#: As réguas de tier do §3. A `aegea` é o rascunho de score da companhia: uma
#: negativa no Valor pesa dez vezes uma de blog local.
REGUAS_DE_TIER: dict[str, dict[str, float]] = {
    "aegea": {Tier.MUITO_RELEVANTE: 10, Tier.RELEVANTE: 5, Tier.MENOS_RELEVANTE: 1},
    "suave": {Tier.MUITO_RELEVANTE: 5, Tier.RELEVANTE: 3, Tier.MENOS_RELEVANTE: 1},
    "forte": {Tier.MUITO_RELEVANTE: 20, Tier.RELEVANTE: 5, Tier.MENOS_RELEVANTE: 1},
    "igual": {Tier.MUITO_RELEVANTE: 1, Tier.RELEVANTE: 1, Tier.MENOS_RELEVANTE: 1},
    "so_tier1": {Tier.MUITO_RELEVANTE: 1, Tier.RELEVANTE: 0, Tier.MENOS_RELEVANTE: 0},
}

#: As réguas de engajamento do §3, e qual soma de `score_mes_fonte` cada uma
#: consome. O nome da coluna mora aqui porque é a régua que decide qual somar.
REGUAS_DE_ENGAJAMENTO: dict[str, str] = {
    "n": "mencoes",
    "log": "soma_log",
    "bruto": "soma_engajamento",
    "cargo": "soma_cargo",
}

#: A régua que só conta menções. É o piso de toda medição — e o destino de quem
#: não tem o dado que a régua escolhida pede. Ver `regua_da_fonte`.
REGUA_DE_CONTAGEM = "n"

#: As faixas do §2, da melhor para a pior — `faixa_de` devolve a primeira que
#: o score alcança.
FAIXAS: tuple[tuple[int, str, str], ...] = (
    (85, "Referência", "reputação é ativo de valor"),
    (70, "Sólido", "margem para absorver ruído"),
    (55, "Estável", "equilíbrio frágil entre lentes"),
    (40, "Atenção", "exige plano de recuperação"),
    (0, "Crítico", "risco ao valor da companhia"),
)

#: O peso do cargo de quem postou (§3, régua `cargo`). Aplicado na INGESTÃO,
#: e não aqui: o que chega em `score_mes_fonte` já é a soma.
PESO_DO_CARGO: dict[str, float] = {
    "presidente": 5,
    "ministro": 5,
    "governador": 5,
    "senador": 4,
    "deputado_federal": 4,
    "deputado_estadual": 3,
    "prefeito": 3,
    "vereador": 2,
}
PESO_DE_CARGO_PADRAO = 1.0


def peso_do_cargo(cargo: str | None) -> float:
    """Quanto vale a voz de quem postou. Sem cargo conhecido, vale 1."""
    if not cargo:
        return PESO_DE_CARGO_PADRAO
    return PESO_DO_CARGO.get(cargo.strip().lower(), PESO_DE_CARGO_PADRAO)


def peso_do_engajamento(engajamento: int | None) -> float:
    """`1 + log10(1 + engajamento)` — a régua recomendada do §3.

    Comprime a cauda: um post com 3.000 interações vale ~4,5, e um com 1
    interação vale ~1,3. Sem a compressão, um viral sozinho decide o mês.
    """
    return 1 + math.log10(1 + max(0, engajamento or 0))


def medida_da_mencao(regua: str, cargo: str | None, engajamento: int | None) -> float:
    """O que UMA menção soma pela régua de engajamento dada.

    É a versão menção a menção de `SomasDaFonte.medida`: lá a ingestão já somou
    a coluna que cada régua consome; aqui a menção ainda está crua, e a mesma
    escolha se faz sobre os campos dela. Morava como função interna de
    `repositorio_score.pesos_por_tema`, e a consulta em profundidade precisava
    dela de novo — dois lugares para a mesma régua é como elas divergem.
    """
    if regua == "log":
        return peso_do_engajamento(engajamento)
    if regua == "bruto":
        return float(engajamento or 0)
    if regua == "cargo":
        return peso_do_cargo(cargo)
    return 1.0


def peso_do_tier(tier: str | None, regua_tier: str) -> float:
    """Quanto o veículo vale na régua de tier. Sem tier, 1 — como em `ponderar`."""
    if not tier:
        return 1.0
    return REGUAS_DE_TIER[regua_tier].get(tier, 1.0)


def peso_da_mencao(
    tier: str | None,
    cargo: str | None,
    engajamento: int | None,
    calibracao: Calibracao,
    regua: str,
) -> float:
    """O `w` de uma menção: tier do veículo × medida de engajamento.

    A RÉGUA DE ENGAJAMENTO VEM DE FORA, e é a do MÊS da lente (ver
    `regua_da_lente`): decidi-la por menção somaria curtida com menção dentro da
    mesma razão. Somando `w` de todas as menções do mês chega-se ao mesmo total
    que `ponderar` tira de `score_mes_fonte` — é o que faz o impacto de uma
    matéria fechar com a nota.
    """
    return peso_do_tier(tier, calibracao.regua_tier) * medida_da_mencao(regua, cargo, engajamento)


@dataclass(frozen=True, slots=True)
class Contagem:
    """O que se soma de um lado da fórmula, já ponderado."""

    positivo: float = 0
    neutro: float = 0
    negativo: float = 0

    @property
    def total(self) -> float:
        return self.positivo + self.neutro + self.negativo

    def __add__(self, outra: Contagem) -> Contagem:
        return Contagem(
            self.positivo + outra.positivo,
            self.neutro + outra.neutro,
            self.negativo + outra.negativo,
        )


def ns(contagem: Contagem) -> float | None:
    """O saldo de sentimento, de −1 a 1.

    TOTAL ZERO É "SEM DADO", e não zero: uma lente sem menção nenhuma no mês
    não é uma lente neutra — ela não foi medida, e entrar como 50 no índice
    inventaria equilíbrio onde há silêncio. Por isso devolve `None`, e quem
    chama tira a lente do cálculo (§2.2).
    """
    if contagem.total == 0:
        return None
    return (contagem.positivo - contagem.negativo) / contagem.total


def para_score(valor_ns: float) -> int:
    """O NS na escala de 0 a 100 (§2.3)."""
    return round((valor_ns + 1) / 2 * 100)


def faixa_de(score: int) -> tuple[str, str]:
    """O rótulo e a leitura da faixa em que o score caiu."""
    for minimo, rotulo, leitura in FAIXAS:
        if score >= minimo:
            return rotulo, leitura
    return FAIXAS[-1][1], FAIXAS[-1][2]  # pragma: no cover - 0 já cai na última


@dataclass(frozen=True, slots=True)
class Calibracao:
    """A régua em vigor. Espelha uma linha de `score_config`."""

    pesos: dict[str, int] = field(default_factory=dict)
    regua_tier: str = "aegea"
    regua_engajamento: str = "n"
    fontes_desligadas: frozenset[str] = frozenset()
    #: Os cortes dos detectores de sinal, só os que foram ajustados. O que não
    #: está aqui vale o padrão de fábrica — ver `dominio/sinais_da_lente`.
    limites: dict[str, float] = field(default_factory=dict)
    #: A fatia de cada lente no radial da Visão geral tem a largura do peso
    #: efetivo. Falso deixa todas iguais — e esconde a ponderação que o número
    #: ao lado aplicou.
    radial_por_peso: bool = True

    def __post_init__(self) -> None:
        if self.regua_tier not in REGUAS_DE_TIER:
            validas = ", ".join(sorted(REGUAS_DE_TIER))
            raise RegraViolada(f"Régua de tier inválida: {self.regua_tier!r}. Use {validas}.")
        if self.regua_engajamento not in REGUAS_DE_ENGAJAMENTO:
            validas = ", ".join(sorted(REGUAS_DE_ENGAJAMENTO))
            raise RegraViolada(
                f"Régua de engajamento inválida: {self.regua_engajamento!r}. Use {validas}."
            )
        for lente, peso in self.pesos.items():
            if not 0 <= peso <= 60:
                raise RegraViolada(f"Peso da lente {lente!r} fora da faixa: {peso}. Use de 0 a 60.")

    def ligada(self, fonte: str) -> bool:
        return fonte not in self.fontes_desligadas

    def peso(self, lente: str, padrao: int) -> int:
        return self.pesos.get(lente, padrao)


def formula_aplicada(lente: str, calibracao: Calibracao) -> str:
    """A fórmula aplicada, escrita — é a explicação que a tela mostra.

    GERADA, E NÃO FIXA: ela muda com a régua, e um texto escrito à mão passaria
    a mentir no primeiro ajuste da calibração.

    MORAVA EM `api/score.py` COMO `_formula`, privada, e `api/lentes.py` a
    importava de lá. Está aqui porque é a régua se explicando: lê
    `REGUAS_DE_TIER` e `REGUAS_DE_ENGAJAMENTO`, que já moram neste módulo — a
    mudança TIROU um import em vez de acrescentar.
    """
    base = "NS = (positivas − negativas) ÷ total; score = (NS + 1) ÷ 2 × 100."
    if lente in ("imprensa", "mercado"):
        pesos = REGUAS_DE_TIER[calibracao.regua_tier]
        return (
            f"{base} Cada matéria vale {pesos['muito_relevante']:g} (Tier 1), "
            f"{pesos['relevante']:g} (Tier 2) ou {pesos['menos_relevante']:g} (Tier 3)."
        )
    if lente in ("sociedade", "clientes"):
        comoR = {
            "n": "cada menção vale 1",
            "log": "cada menção vale 1 + log₁₀(1 + engajamento)",
            "bruto": "cada menção vale o seu engajamento",
            "cargo": "cada menção vale o peso do cargo de quem postou",
        }[calibracao.regua_engajamento]
        return (
            f"{base} {comoR[0].upper() + comoR[1:]}. Com mais de uma fonte, "
            "as menções das duas entram na mesma conta — um denominador só."
        )
    return f"{base} Vem do clima das interações registradas neste painel."


@dataclass(frozen=True, slots=True)
class FiltroDeMencoes:
    """O recorte de uma lente na tela, por qualquer dimensão da menção.

    TODAS SÃO SOBRE `mencao`, e nenhuma existe em `score_mes_fonte` (o agregado
    que a ingestão grava): aquela tabela só tem grão de (fonte, mês, sentimento,
    tier). Um filtro de veículo, tema ou UF não tem como ler dali — tem de
    agregar `mencao` na hora. Ver `repositorio_score.somas_da_lente_filtradas`.

    É UM RECORTE DE TELA, E NÃO CALIBRAÇÃO: a régua (`Calibracao`) é decisão
    de coordenação, versionada, e vale para todo mundo que olhar o índice.
    Este filtro é exploração de quem está lendo — por isso a nota recalculada
    com ele ativo não é "a nota do mês", e a tela precisa dizer isso.

    AS QUATRO ÚLTIMAS VIERAM DO PADRÃO AEGEA (0055), e elas fecham uma porta que
    eu havia aberto para o vazio: o endpoint de opções passou a oferecer perfil do
    autor, UF, subtema e autor, e este recorte não os conhecia. A tela ofereceria
    a escolha, o servidor ignoraria em silêncio e devolveria o mês inteiro como se
    fosse o recorte — a pior forma de não funcionar, porque parece ter funcionado.

    EMPILHAM-SE, e é o nível 3 do pacote: escolher uma UF e, dentro dela, um
    perfil. Todas as dimensões preenchidas valem JUNTAS — cada uma é um `and` na
    consulta, nunca a última vencendo as outras.

    CADA DIMENSÃO É UMA TUPLA, não um valor só — MULTISSELEÇÃO por pedido
    (27/11/2026): marcar dois veículos é "o OU dos dois", não troca de escolha.
    O `and` entre dimensões continua (veículo E tier), só o `or` DENTRO de uma
    dimensão é novo. `__post_init__` aceita `str` solto, qualquer sequência, ou
    `None`, e normaliza para tupla — por isso quase nenhuma das ~180 chamadas de
    teste existentes (`FiltroDeMencoes(tier="T1")`) precisou mudar.
    """

    tier: tuple[str, ...] = ()
    veiculo: tuple[str, ...] = ()
    atributo: tuple[str, ...] = ()
    tema_texto: tuple[str, ...] = ()
    perfil_autor: tuple[str, ...] = ()
    uf: tuple[str, ...] = ()
    subtema: tuple[str, ...] = ()
    autor: tuple[str, ...] = ()
    #: A concessionária como o fornecedor a nomeia (`mencao.unidade_texto`). É a
    #: terceira dimensão prioritária do pacote, e era a única dos dois painéis da
    #: lente sem lugar aqui: clicar na barra de uma concessionária não tinha para
    #: onde ir.
    empresa: tuple[str, ...] = ()
    #: A TAXONOMIA DE TEMAS DO CRM (v4), pelo NOME de cada nível: o pilar (N1,
    #: `bloco_tema`), o tema estratégico (N2, `macro_tema`) e o tema (N3,
    #: `tema`). Casam pela menção ligada a um tema do cadastro (`tema_id`) —
    #: é o vínculo que a carga real traz; menção só com o texto do fornecedor
    #: não entra em nenhum dos três.
    tema_n1: tuple[str, ...] = ()
    tema_n2: tuple[str, ...] = ()
    tema_n3: tuple[str, ...] = ()
    #: O SENTIMENTO DA MENÇÃO (`pos`/`neu`/`neg`), filtro rápido da Imprensa por
    #: pedido — o mesmo gesto do termômetro no CRM dos Stakeholders.
    sentimento: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        #: NORMALIZA CADA CAMPO PARA TUPLA — aceita o `str` solto de sempre (uma
        #: rota que manda `tier=T1`), uma lista/tupla (multisseleção) ou `None`
        #: (campo vazio), sempre o mesmo contrato por dentro. `object.__setattr__`
        #: porque a classe é `frozen`.
        for campo in (
            "tier",
            "veiculo",
            "atributo",
            "tema_texto",
            "perfil_autor",
            "uf",
            "subtema",
            "autor",
            "empresa",
            "tema_n1",
            "tema_n2",
            "tema_n3",
            "sentimento",
        ):
            valor = getattr(self, campo)
            if valor is None:
                normalizado: tuple[str, ...] = ()
            elif isinstance(valor, str):
                normalizado = (valor,)
            else:
                normalizado = tuple(valor)
            object.__setattr__(self, campo, normalizado)

    @property
    def ativo(self) -> bool:
        return any(
            (
                self.tier,
                self.veiculo,
                self.atributo,
                self.tema_texto,
                self.perfil_autor,
                self.uf,
                self.subtema,
                self.autor,
                self.empresa,
                self.tema_n1,
                self.tema_n2,
                self.tema_n3,
                self.sentimento,
            )
        )


@dataclass(frozen=True, slots=True)
class SomasDaFonte:
    """As somas de uma fonte num mês, no grão em que o banco as guarda.

    Uma instância por (fonte, sentimento, tier) — é a linha de
    `score_mes_fonte`. `ponderar` escolhe qual soma usar e quanto ela vale.
    """

    fonte: str
    sentimento: str
    tier: str
    mencoes: float = 0
    soma_log: float = 0
    soma_engajamento: float = 0
    soma_cargo: float = 0

    def medida(self, regua_engajamento: str) -> float:
        return float(getattr(self, REGUAS_DE_ENGAJAMENTO[regua_engajamento]))


def regua_da_fonte(somas: list[SomasDaFonte], regua_engajamento: str) -> str:
    """A régua de engajamento que ESTA fonte consegue cumprir.

    ONDE NÃO HÁ O DADO, CADA MENÇÃO VALE 1 — e a fonte continua na conta.

    Sem isto, escolher uma régua de engajamento APAGAVA lentes inteiras, em
    silêncio. Recorte de jornal não tem curtida, interação de CRM menos ainda: a
    soma de engajamento delas é zero, a fonte saía com total zero, total zero é
    fonte sem dado, e lente sem fonte com dado sai do numerador E do
    denominador. Medido em junho de 2026: na régua bruta, QUATRO das cinco
    lentes saíam, e o ISR 42 que sobrava era a Sociedade digital sozinha se
    passando pelo índice da companhia. Nenhum erro, nenhum aviso.

    E VARIAVA DE MÊS PARA MÊS, que é o pior: a lente Clientes tem engajamento em
    janeiro, fevereiro, março e maio, e zero em abril e junho. Na régua bruta ela
    entrava no índice em quatro meses e saía em dois — a curva deixava de ser
    comparável consigo mesma.

    A DECISÃO É POR FONTE, E NUNCA POR LINHA. Numa fonte com engajamento em
    parte das linhas, cair para menções só nas outras somaria grandezas
    diferentes dentro da mesma razão — 500 menções contra 122 interações — e a
    linha SEM o dado venceria justamente por não tê-lo. Por fonte, numerador e
    denominador são da mesma grandeza. Entre fontes não há problema: o que se
    compara depois já é NS, que é adimensional.
    """
    if regua_engajamento == REGUA_DE_CONTAGEM:
        return REGUA_DE_CONTAGEM
    if any(linha.medida(regua_engajamento) for linha in somas):
        return regua_engajamento
    return REGUA_DE_CONTAGEM


def regua_da_lente(
    somas_por_fonte: dict[str, list[SomasDaFonte]], regua_engajamento: str
) -> str:
    """A régua que TODAS as fontes da lente conseguem cumprir.

    ACHADO DE REVISÃO, e ele nasceu do denominador único. Enquanto a lente era a
    média dos NS de cada fonte, decidir a régua POR FONTE era certo: o que se
    comparava depois era NS, adimensional, e uma fonte sem engajamento entrava
    medida em menções sem contaminar a outra.

    SOMAR AS CONTAGENS TIROU ESSA PROTEÇÃO: com um denominador só, uma fonte
    medida em engajamento e outra em menções fazem o denominador somar grandezas
    diferentes — 5.900 curtidas com 100 menções —, e a fonte sem o dado vence
    justamente por não tê-lo.

    A RÉGUA PASSA A SER DO CONJUNTO: se qualquer fonte com dado não cumpre a
    régua pedida, a lente inteira é medida por contagem. O preço está dito: ligar
    engajamento numa lente onde uma das fontes não o manda rebaixa a lente toda.
    É menor que o de uma nota que soma curtida com menção.
    """
    if regua_engajamento == REGUA_DE_CONTAGEM:
        return REGUA_DE_CONTAGEM
    for somas in somas_por_fonte.values():
        if regua_da_fonte(somas, regua_engajamento) == REGUA_DE_CONTAGEM:
            return REGUA_DE_CONTAGEM
    return regua_engajamento


def ponderar(
    somas: list[SomasDaFonte], calibracao: Calibracao, regua: str | None = None
) -> Contagem:
    """As somas de uma fonte viram os três números da fórmula.

    DUAS RÉGUAS, UMA MULTIPLICAÇÃO. O tier diz quanto vale a matéria pelo
    veículo; a régua de engajamento diz o que se soma de cada menção. Onde não
    há tier (redes, canais próprios, CRM), o peso é 1 — a linha entra com a
    sua medida e nada mais.
    """
    pesos_de_tier = REGUAS_DE_TIER[calibracao.regua_tier]

    def peso_do_veiculo(linha: SomasDaFonte) -> float:
        return pesos_de_tier.get(linha.tier, 1.0) if linha.tier else 1.0

    # O TIER PENEIRA ANTES DA RÉGUA DE ENGAJAMENTO, e a ordem é a regra: em "só
    # tier 1" as linhas de tier 2 e 3 valem zero e já não são desta conta, então
    # não é nelas que se pergunta se a fonte tem engajamento. Perder uma fonte
    # por não ter tier 1 é o que "só tier 1" pede, e continua valendo; perdê-la
    # por não ter curtida não é o que régua nenhuma pediu.
    contam = [linha for linha in somas if peso_do_veiculo(linha) != 0]
    #: A RÉGUA PODE VIR DE FORA, e é `medir_lente` quem a manda: numa lente com
    #: várias fontes ela é do CONJUNTO (ver `regua_da_lente`), senão o
    #: denominador único somaria grandezas diferentes. Sem o parâmetro, a decisão
    #: é desta fonte — é como a ingestão e os testes de uma fonte só a chamam.
    regua = regua or regua_da_fonte(contam, calibracao.regua_engajamento)

    total = Contagem()
    for linha in contam:
        valor = linha.medida(regua) * peso_do_veiculo(linha)
        if linha.sentimento == Sentimento.POSITIVO:
            total = total + Contagem(positivo=valor)
        elif linha.sentimento == Sentimento.NEUTRO:
            total = total + Contagem(neutro=valor)
        else:
            total = total + Contagem(negativo=valor)
    return total


@dataclass(frozen=True, slots=True)
class LenteMedida:
    """Uma lente depois da conta: o score, e de onde ele veio."""

    codigo: str
    nome: str
    peso: int
    ns: float | None
    score: int | None
    #: As fontes ligadas que trouxeram dado neste mês.
    fontes: tuple[str, ...] = ()
    #: Verdadeiro quando o número veio de `score_estimativa`, e não de contagem.
    estimado: bool = False
    #: Por que a lente ficou de fora, quando ficou.
    ausencia: str | None = None


def medir_lente(
    *,
    codigo: str,
    nome: str,
    peso: int,
    somas_por_fonte: dict[str, list[SomasDaFonte]],
    calibracao: Calibracao,
    estimativa: float | None = None,
    fontes_cadastradas: tuple[str, ...] = (),
) -> LenteMedida:
    """O score de uma lente no mês.

    UM DENOMINADOR SÓ PARA TODAS AS FONTES, e isto INVERTE a §2.4.

    A REGRA ANTERIOR ERA MÉDIA SIMPLES DOS NS, com uma razão escrita aqui: a
    Bites classifica 4.973 posts e a Approach 1.959, e somar as contagens faz a
    Bites decidir a lente sozinha. Média de NS dava voz igual a cada fornecedor —
    que é o que se quer de duas leituras da mesma realidade.

    O PACOTE DE PRODUÇÃO DAS LENTES (out/2026) manda o contrário, e o dono do
    produto escolheu seguir depois de ver as duas contas: "impacto de qualquer
    conjunto de itens = 50 × Σ(sinal × peso) ÷ Σ(peso de TODOS os itens do mês na
    lente)". A razão é a que sustenta a pirâmide nova: a mesma conta tem de valer
    para a lente, para uma linha de causa, para um recorte e para um item, e com
    um denominador POR FONTE a soma das linhas de causa deixa de dar `nota − 50`.
    Os quatro níveis param de fechar entre si, e é esse fechamento que torna o
    número auditável na frente de quem pergunta.

    O QUE SE PERDE ESTÁ DITO, não escondido: a fonte que classifica mais itens
    passa a pesar mais. Em junho de 2026 a Bites responde por 72% dos itens da
    Sociedade digital, e a lente caiu de 36 para 35.

    A RÉGUA É DO CONJUNTO, e não de cada fonte (ver `regua_da_lente`). Era por
    fonte, e com a média dos NS isso estava certo; com um denominador só, uma
    fonte medida em engajamento e outra em menções fariam o denominador somar
    grandezas diferentes. O que se soma são as contagens já ponderadas de cada
    fonte, todas pela MESMA régua — a que todas conseguem cumprir.

    A ESTIMATIVA SÓ ENTRA ONDE NÃO HÁ MEDIÇÃO. Havendo contagem, ela é
    ignorada: medido ganha de suposto, sempre.
    """
    ligadas = {fonte: somas for fonte, somas in somas_por_fonte.items() if calibracao.ligada(fonte)}
    # DESLIGAR TODAS AS FONTES É DIFERENTE DE NÃO TER NENHUMA. Quem desligou
    # fez isso de propósito, e cair na estimativa devolveria pela porta dos
    # fundos justamente o número que a pessoa tirou do cálculo. Já a lente que
    # simplesmente não teve export no mês — a Imprensa de janeiro a maio, que
    # não tem base da Clipei — é dela que a estimativa do resumo semestral
    # trata.
    #
    # A PERGUNTA SE FAZ SOBRE AS FONTES CADASTRADAS, e não sobre as que têm
    # linha no mês: em janeiro a Clipei está desligada E sem dado, e olhar só
    # para o que tem dado não veria fonte nenhuma — a estimativa passaria por
    # baixo do desligamento, que é justamente o que não pode.
    cadastradas = fontes_cadastradas or tuple(somas_por_fonte)
    if cadastradas and not any(calibracao.ligada(fonte) for fonte in cadastradas):
        return LenteMedida(
            codigo=codigo,
            nome=nome,
            peso=peso,
            ns=None,
            score=None,
            ausencia="todas as fontes desta lente estão desligadas",
        )

    #: AS CONTAGENS SE SOMAM, os NS não. Cada fonte é ponderada pela régua dela e
    #: entra no mesmo balde; o NS sai uma vez, do total.
    total = Contagem()
    com_dado: list[str] = []
    #: UMA RÉGUA PARA A LENTE INTEIRA, decidida antes de somar nada.
    regua = regua_da_lente(ligadas, calibracao.regua_engajamento)
    for fonte, somas in sorted(ligadas.items()):
        contagem = ponderar(somas, calibracao, regua)
        if ns(contagem) is not None:
            total = total + contagem
            com_dado.append(fonte)

    medido = ns(total)
    if medido is not None:
        return LenteMedida(
            codigo=codigo,
            nome=nome,
            peso=peso,
            ns=medido,
            score=para_score(medido),
            fontes=tuple(com_dado),
        )

    if estimativa is not None:
        return LenteMedida(
            codigo=codigo,
            nome=nome,
            peso=peso,
            ns=estimativa,
            score=para_score(estimativa),
            estimado=True,
        )

    return LenteMedida(
        codigo=codigo,
        nome=nome,
        peso=peso,
        ns=None,
        score=None,
        ausencia="sem menção classificada neste mês",
    )


@dataclass(frozen=True, slots=True)
class Indice:
    """O ISR de um mês, com as lentes que o formaram."""

    mes: str
    isr: int | None
    faixa: str
    leitura_da_faixa: str
    lentes: tuple[LenteMedida, ...]

    @property
    def lentes_no_calculo(self) -> tuple[LenteMedida, ...]:
        return tuple(lente for lente in self.lentes if lente.score is not None)

    @property
    def lentes_de_fora(self) -> tuple[LenteMedida, ...]:
        return tuple(lente for lente in self.lentes if lente.score is None)


def calcular_indice(mes: str, lentes: list[LenteMedida]) -> Indice:
    """A média ponderada das lentes que têm dado (§2.5).

    OS PESOS REDISTRIBUEM SOZINHOS. Uma lente sem dado sai da soma do
    denominador também — se a Sociedade (peso 20) fica de fora, as outras
    quatro passam a dividir 80, e não 100. Sem isso, o índice cairia por
    falta de dado e pareceria queda de reputação.
    """
    com_dado = [lente for lente in lentes if lente.score is not None]
    soma_dos_pesos = sum(lente.peso for lente in com_dado)

    if not com_dado or soma_dos_pesos == 0:
        return Indice(
            mes=mes,
            isr=None,
            faixa="Sem dado",
            leitura_da_faixa="nenhuma lente foi medida neste mês",
            lentes=tuple(lentes),
        )

    isr = round(
        sum(lente.score * lente.peso for lente in com_dado) / soma_dos_pesos  # type: ignore[operator]
    )
    rotulo, leitura = faixa_de(isr)
    return Indice(mes=mes, isr=isr, faixa=rotulo, leitura_da_faixa=leitura, lentes=tuple(lentes))


def pesos_exatos(indice: Indice) -> dict[str, float]:
    """A fração real de cada lente no índice, sem arredondar.

    É COM ESTA QUE O ÍNDICE PONDERA. A versão inteira existe para a TELA não
    exibir uma composição que soma 101; usá-la na decomposição por tema
    introduziria um erro que a conta promete não ter.
    """
    total = sum(lente.peso for lente in indice.lentes_no_calculo)
    if not total:
        return {}
    return {lente.codigo: lente.peso / total * 100 for lente in indice.lentes_no_calculo}


def pesos_efetivos(indice: Indice) -> dict[str, int]:
    """Quanto cada lente pesou DE FATO, em porcento inteiro, somando 100.

    ARREDONDAR CADA UMA POR SI NÃO FECHA. Com uma lente de 15 fora do cálculo,
    30/85, 20/85, 20/85 e 15/85 viram 35 + 24 + 24 + 18 = 101 — e a tela passa
    a exibir uma composição impossível, que é o tipo de detalhe que destrói a
    confiança num número que a diretoria vai citar.

    O resto é distribuído pelas MAIORES FRAÇÕES: quem mais perdeu no
    arredondamento recebe o ponto que sobra. É o método de Hamilton, o mesmo de
    repartição de cadeiras — e o que mais se aproxima da proporção real.

    MORAVA EM `api/score.py`, e não era lugar. A promessa "soma exatamente 100"
    é uma regra do índice, com casos de borda que são dela e de mais ninguém:
    empate na fração, uma lente só, lente de peso zero, nenhuma lente. Como
    função privada de um módulo de rota, ela só se alcançava montando banco e
    subindo HTTP — dois cenários davam para escrever, e os outros ficavam sem
    prova. A regra é do domínio; a rota só a serializa.
    """
    exatos = pesos_exatos(indice)
    if not exatos:
        return {}

    inteiros = {codigo: int(valor) for codigo, valor in exatos.items()}
    sobra = 100 - sum(inteiros.values())

    # Empate na fração desempata pelo código: duas lentes igualmente
    # prejudicadas precisam de uma ordem, e qualquer uma estável serve.
    por_fracao = sorted(exatos, key=lambda codigo: (-(exatos[codigo] - inteiros[codigo]), codigo))
    for codigo in por_fracao[:sobra]:
        inteiros[codigo] += 1
    return inteiros
