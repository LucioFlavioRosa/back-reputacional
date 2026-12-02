"""O recorte da tela (tier/veículo/atributo/tema) no dossiê da lente.

POR QUE UM ARQUIVO À PARTE, e não dentro de `test_lentes_v2.py`: aquele banco
de teste nasce vazio de `mencao` — os testes existentes provam a FORMA do
dossiê (quatro KPIs, dois painéis, fichas) sem precisar de dado real. Provar
que o filtro realmente muda a nota exige inserir `mencao` de verdade, com
tier/veículo/atributo/tema variados, e isso merece seu próprio cenário.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.api.lentes import obter_dossie, obter_opcoes_de_filtro, obter_recorte
from app.banco import repositorio_lentes
from app.banco.tabelas_catalogo import Tema
from app.banco.tabelas_lentes import EventoMercado
from app.banco.tabelas_score import Lente, Mencao, ScoreFonte, ScoreMesFonte
from app.dominio.score import peso_do_cargo, peso_do_engajamento
from tests.test_e2e_postgres import URL

_engine = create_engine(URL, pool_pre_ping=True)

MES = date(2026, 6, 1)


@pytest.fixture
def sessao():
    conexao = _engine.connect()
    transacao = conexao.begin()
    sessao = Session(bind=conexao, expire_on_commit=False)
    try:
        yield sessao
    finally:
        sessao.close()
        transacao.rollback()
        conexao.close()


@dataclass
class _QuemOlha:
    administra_dicionarios: bool = False
    ve_diretorio: bool = True


@pytest.fixture
def imprensa_de_junho(sessao):
    """Seis matérias de Clipei em junho/2026: duas de cada tier, metade do
    veículo A (atributo "Qualidade") e metade do B (atributo "Preço"), com
    sentimento oposto entre os dois grupos — para o filtro ter o que separar.

    TAMBÉM grava `score_mes_fonte` com a MESMA soma — não é redundância, é o
    que faz o caminho SEM filtro (que só lê o agregado, nunca `mencao`) ter
    nota: sem isto, a nota viria `None` ("sem menção classificada") mesmo
    com seis menções no banco, porque é assim que a ingestão de verdade
    preenche aquela tabela, e este teste não roda ingestão nenhuma.
    """
    clipei = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "clipei")).one()
    linhas = [
        # tier, veiculo, atributo, tema_texto, sentimento
        ("muito_relevante", "Veículo A", "Qualidade", "Tarifa", "pos"),
        ("muito_relevante", "Veículo A", "Qualidade", "Tarifa", "pos"),
        ("relevante", "Veículo B", "Preço", "Obras", "neg"),
        ("relevante", "Veículo B", "Preço", "Obras", "neg"),
        ("menos_relevante", "Veículo A", "Qualidade", "Tarifa", "neu"),
        ("menos_relevante", "Veículo B", "Preço", "Obras", "neu"),
    ]
    for tier, veiculo, atributo, tema_texto, sentimento in linhas:
        sessao.add(
            Mencao(
                fonte_id=clipei.id,
                mes=MES,
                sentimento=sentimento,
                tier=tier,
                veiculo=veiculo,
                atributo=atributo,
                tema_texto=tema_texto,
            )
        )

    por_grupo: dict[tuple[str, str], int] = {}
    for tier, _veiculo, _atributo, _tema, sentimento in linhas:
        por_grupo[(sentimento, tier)] = por_grupo.get((sentimento, tier), 0) + 1
    for (sentimento, tier), mencoes in por_grupo.items():
        sessao.add(
            ScoreMesFonte(
                fonte_id=clipei.id,
                mes=MES,
                sentimento=sentimento,
                tier=tier,
                mencoes=mencoes,
                soma_log=mencoes * peso_do_engajamento(None),
                soma_engajamento=0,
                soma_cargo=mencoes * peso_do_cargo(None),
            )
        )

    sessao.flush()
    return linhas


@pytest.fixture
def institucional_de_junho(sessao):
    """Três matérias da `clipei_institucional` em junho/2026, uma de cada tier.

    POR QUE UM FIXTURE PRÓPRIO, e não o `imprensa_de_junho` com outra fonte: o
    que se prova aqui é que a lente certa recebe a lista certa, e as duas
    precisam de menção na SUA fonte para que trocá-las não passe verde.

    DUAS COLUNAS, DE PROPÓSITO: veículo e tier são exatamente as que a tabela de
    matérias desenha, e a razão pela qual `LENTES_COM_VEICULO_E_TIER` existe.
    """
    fonte = sessao.scalars(
        select(ScoreFonte).where(ScoreFonte.codigo == "clipei_institucional")
    ).one()
    for tier, veiculo, sentimento in (
        ("muito_relevante", "Agência Brasil", "pos"),
        ("relevante", "Diário Oficial", "neu"),
        ("menos_relevante", "Diário Oficial", "neg"),
    ):
        sessao.add(
            Mencao(
                fonte_id=fonte.id,
                mes=MES,
                sentimento=sentimento,
                tier=tier,
                veiculo=veiculo,
                atributo="Governança",
                tema_texto="Regulação",
            )
        )
    sessao.flush()


def _itens(sessao, codigo: str = "imprensa", **filtro):
    """A lista de itens do MODAL de aprofundamento (rota do recorte), que o
    clique num veículo do Termômetro abre.

    MESMA FUNÇÃO (materias_recentes) que `dossie.ultimas_materias` usa desde
    27/11/2026 — ver os testes logo abaixo de `test_filtrar_por_tier_muda_a_
    nota_e_marca_o_recorte`.
    """
    parametros = dict(
        tier=None, veiculo=None, atributo=None, tema=None, perfil_autor=None, uf=None,
        subtema=None, autor=None, empresa=None, tema_n1=None, tema_n2=None, tema_n3=None,
        sentimento=None,
    )
    parametros.update(filtro)
    return obter_recorte(
        sessao=sessao, usuario=_QuemOlha(), codigo=codigo, mes="2026-06", **parametros
    ).itens_do_recorte

def _dossie(sessao, **filtro):
    return obter_dossie(
        sessao=sessao, usuario=_QuemOlha(), codigo="imprensa", mes="2026-06", **filtro
    )


def test_sem_filtro_usa_todas_as_mencoes_e_nao_se_marca_como_recorte(sessao, imprensa_de_junho):
    dossie = _dossie(sessao)

    assert dossie.recorte_filtrado is False
    assert dossie.delta_versus == "mes_anterior"
    # Pesos do tier (régua "aegea"): 10/5/1. positivo=2*10=20, negativo=2*5=10,
    # neutro=2*1=2 -> NS = (20-10)/32 = 0,3125 -> score = round(65,625) = 66.
    assert dossie.nota == 66


def test_evolucao_fala_de_materia_e_nao_repete_a_manchete_da_nota(sessao, imprensa_de_junho):
    """A conclusão do gráfico de Evolução precisa bater com o que ele desenha
    (contagem de matéria) — e não repetir a manchete do Destaque, que fala da
    nota. 2 positivas, 2 neutras, 2 negativas: 33% cada."""
    dossie = _dossie(sessao)

    assert dossie.evolucao.titulo == "Evolução das matérias"
    assert dossie.evolucao.conclusao == (
        "6 matérias em junho: 33% positivas, 33% neutras, 33% negativas."
    )
    assert dossie.evolucao.conclusao != dossie.manchete


def test_filtrar_por_tier_muda_a_nota_e_marca_o_recorte(sessao, imprensa_de_junho):
    """Só o tier muito_relevante: as duas matérias positivas do Veículo A."""
    dossie = _dossie(sessao, tier="muito_relevante")

    assert dossie.recorte_filtrado is True
    assert dossie.delta_versus == "sem_filtro"
    # 2 positivas, 0 neutras, 0 negativas -> NS = 1 -> score = 100.
    assert dossie.nota == 100
    # vs. a nota sem filtro (66): delta = 100 - 66 = 34.
    assert dossie.delta == 34


def test_ultimas_materias_volta_ao_dossie_e_bate_com_o_modal(sessao, imprensa_de_junho):
    """27/11/2026: o popup do mês saiu (PPT "Considerações Painel KPIs e
    Risck", slide 10) e "Últimas matérias" voltou pro corpo do dossiê — mesma
    leitura que o modal de aprofundamento já mostrava, só que direto na home,
    sem precisar clicar."""
    dossie = _dossie(sessao)

    assert dossie.ultimas_materias.titulo == "Matérias Recentes"
    assert dossie.ultimas_materias.tipo == "tabela"
    assert len(dossie.ultimas_materias.dados) == 6
    assert dossie.ultimas_materias.dados == _itens(sessao).dados


def test_ultimas_materias_reage_ao_filtro_da_tela(sessao, imprensa_de_junho):
    """O mesmo pedido (slide 10): a lista nasce filtrável de graça, porque usa
    o `filtro` que já chega no endpoint — sem rota nova."""
    sem_filtro = _dossie(sessao)
    filtrado = _dossie(sessao, tier="muito_relevante")

    assert len(filtrado.ultimas_materias.dados) == 2
    assert all(linha["veiculo"] == "Veículo A" for linha in filtrado.ultimas_materias.dados)
    assert len(filtrado.ultimas_materias.dados) < len(sem_filtro.ultimas_materias.dados)


def test_filtrar_por_veiculo_muda_a_nota_tambem(sessao, imprensa_de_junho):
    """Só o Veículo B: negativo=2*5=10 (tier relevante), neutro=1*1=1 (tier
    menos_relevante) -> NS = (0-10)/11 ≈ -0,909 -> score = round(4,545) = 5."""
    dossie = _dossie(sessao, veiculo="Veículo B")

    assert dossie.recorte_filtrado is True
    assert dossie.nota == 5


def test_filtrar_por_sentimento_fica_so_com_aquele_sentimento(sessao, imprensa_de_junho):
    """Só as negativas (as duas do Veículo B): NS = -1 -> score = 0. É o filtro
    rápido de Sentimento da Imprensa, o mesmo gesto do termômetro no CRM."""
    dossie = _dossie(sessao, sentimento="neg")

    assert dossie.recorte_filtrado is True
    assert dossie.nota == 0
    opcoes = obter_opcoes_de_filtro(
        sessao=sessao, usuario=_QuemOlha(), codigo="imprensa", mes="2026-06"
    )
    assert set(opcoes.sentimentos) == {"pos", "neu", "neg"}


def test_filtrar_por_atributo_e_tema_restringe_igual_a_veiculo(sessao, imprensa_de_junho):
    """"Qualidade" e "Tarifa" são sinônimos de Veículo A neste cenário:
    positivo=2*10=20 (tier muito_relevante), neutro=1*1=1 (tier
    menos_relevante) -> NS = 20/21 ≈ 0,952 -> score = round(97,619) = 98."""
    por_atributo = _dossie(sessao, atributo="Qualidade")
    por_tema = _dossie(sessao, tema="Tarifa")

    assert por_atributo.nota == por_tema.nota == 98


def test_painel_a_so_mostra_o_tier_filtrado(sessao, imprensa_de_junho):
    dossie = _dossie(sessao, tier="relevante")

    (painel_a,) = (p for p in dossie.paineis if p.tipo == "barras_100")
    rotulos = {linha["rotulo"] for linha in painel_a.dados}
    assert rotulos == {"Tier 2"}


def test_filtro_de_veiculo_nao_afeta_tier_nem_atributo(sessao, imprensa_de_junho):
    """Os quatro filtros são independentes: pedir só `veiculo` não implica
    nenhuma restrição de tier/atributo/tema."""
    dossie = _dossie(sessao, veiculo="Veículo A")

    (painel_a,) = (p for p in dossie.paineis if p.tipo == "barras_100")
    rotulos = {linha["rotulo"] for linha in painel_a.dados}
    # Veículo A tem matérias em DOIS tiers (muito_relevante e menos_relevante).
    assert rotulos == {"Tier 1", "Tier 3"}


def test_opcoes_de_filtro_lista_so_o_que_existe_no_mes(sessao, imprensa_de_junho):
    opcoes = obter_opcoes_de_filtro(
        sessao=sessao, usuario=_QuemOlha(), codigo="imprensa", mes="2026-06"
    )

    assert set(opcoes.tiers) == {"muito_relevante", "relevante", "menos_relevante"}
    assert set(opcoes.veiculos) == {"Veículo A", "Veículo B"}
    assert set(opcoes.atributos) == {"Qualidade", "Preço"}
    assert set(opcoes.temas) == {"Tarifa", "Obras"}


def test_opcoes_de_filtro_vazias_fora_do_mes_semeado(sessao, imprensa_de_junho):
    opcoes = obter_opcoes_de_filtro(
        sessao=sessao, usuario=_QuemOlha(), codigo="imprensa", mes="2026-01"
    )

    assert opcoes.tiers == opcoes.veiculos == opcoes.atributos == opcoes.temas == []


# -- o drill-down: últimas matérias ----------------------------------------------


def test_materias_recentes_mostra_as_seis_abaixo_do_teto(sessao, imprensa_de_junho):
    """Seis menções semeadas, teto de 15 (`TETO_DAS_ULTIMAS_MATERIAS`, por
    pedido: o card rola e mostra as 15 últimas) — as seis aparecem."""
    bloco = _itens(sessao)
    assert bloco.tipo == "tabela"
    assert bloco.subtipo == "materias"
    assert len(bloco.dados) == 6
    # Nenhuma das seis menções do fixture tem `data` — a ordenação cai para
    # `criado_em`, mas o que este teste trava é só o teto, não a ordem exata.
    assert {linha["veiculo"] for linha in bloco.dados} <= {"Veículo A", "Veículo B"}


def test_materias_recentes_respeita_o_mesmo_filtro_da_tela(sessao, imprensa_de_junho):
    """Filtrar por tier muito_relevante deixa só as duas matérias daquele
    tier — o mesmo recorte que já muda a nota e o painel A."""
    linhas = _itens(sessao, tier="muito_relevante").dados
    assert len(linhas) == 2
    assert {linha["tier"] for linha in linhas} == {"Tier 1"}
    assert {linha["veiculo"] for linha in linhas} == {"Veículo A"}


def test_a_institucional_traz_materia_COMO_A_IMPRENSA(sessao, institucional_de_junho):
    """A Institucional é CLIPPING, e a lista dela tem as mesmas duas colunas.

    ERA O CONTRÁRIO ATÉ AQUI, e o teste de antes dizia por quê: "a lente
    Institucional lê o CRM, não `mencao` — não há matéria lá". Isso morreu na
    `0111`/`0112`: ela passou a espelhar a Clipei recortada pela subcategoria
    "Institucional" do Cadastro de Instituições, e a fonte `crm` dela foi
    aposentada com `ativo = false`.

    O QUE A TELA DIZIA ENQUANTO ISSO: "Esta lente não traz matéria de clipping
    na carga", escrito na ficha de um bloco vazio — uma afirmação falsa sobre o
    dado, sobre uma lente que tem matéria. É o defeito que este teste tranca.
    """
    bloco = _itens(sessao, codigo="institucional")

    assert bloco.tipo == "tabela"
    assert bloco.subtipo == "materias"
    assert len(bloco.dados) == 3
    assert {linha["veiculo"] for linha in bloco.dados} == {"Agência Brasil", "Diário Oficial"}
    #: AS DUAS COLUNAS QUE A MEDIDA JUSTIFICA — veículo e tier, as mesmas da
    #: Imprensa (ver `test_materias_recentes_respeita_o_mesmo_filtro_da_tela`).
    assert {linha["tier"] for linha in bloco.dados} == {"Tier 1", "Tier 2", "Tier 3"}
    assert not bloco.ficha.lacunas


@pytest.mark.parametrize(
    ("codigo", "fonte"),
    [
        ("imprensa", "clipei"),
        ("mercado", "clipei_investidores"),
        ("institucional", "clipei_institucional"),
    ],
)
def test_as_opcoes_do_filtro_escondem_o_autor_de_quem_nao_ve_o_diretorio(sessao, codigo, fonte):
    """O nome do jornalista não sai nas opções para quem não vê o diretório.

    ACHADO DA REVISÃO DO CODEX. A Base das Lentes fechava os três pontos dela
    (listagem, filtro e opções) pela declaração `nomeia_o_diretorio`, e ESTA
    rota entregava a lista de autores a qualquer um com `acessa_score`.

    NÃO HAVIA VAZAMENTO DE FATO: a coluna `autor` está vazia nas cinco lentes.
    Por isso este teste SEMEIA um autor — sem isso ele passaria com a rota
    aberta, provando só que a coluna está vazia. É o teste que passa pelo
    motivo errado se escrito sem cuidado.

    AS TRÊS LENTES, porque as três declaram a dimensão desde 24/10/2026.
    """
    da_lente = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == fonte)).one()
    sessao.add(
        Mencao(
            fonte_id=da_lente.id, mes=MES, sentimento="pos",
            tier="muito_relevante", veiculo="Valor Econômico", autor="Joana Repórter",
        )
    )
    sessao.flush()

    def opcoes(ve_diretorio: bool):
        return obter_opcoes_de_filtro(
            sessao=sessao,
            usuario=_QuemOlha(ve_diretorio=ve_diretorio),
            codigo=codigo,
            mes="2026-06",
        )

    assert opcoes(ve_diretorio=True).autores == ["Joana Repórter"]
    assert opcoes(ve_diretorio=False).autores == []
    #: E O RESTO CONTINUA CHEGANDO: esconder o autor não pode esvaziar o
    #: seletor inteiro — seria um "conserto" que quebra a tela para todos.
    assert opcoes(ve_diretorio=False).veiculos == ["Valor Econômico"]


def test_a_sociedade_NAO_esconde_o_autor_porque_ele_nao_e_do_cadastro(sessao):
    """A contraprova da regra: a máscara segue a DECLARAÇÃO, não a coluna.

    A Sociedade tem `autor`, e ele NÃO vem do cadastro — é o perfil que a
    Approach manda dentro da própria linha da planilha ("deolhoemesteio"). A
    dimensão dela não declara `nomeia_o_diretorio`, e por isso o valor continua
    aberto. Sem este teste, esconder autor em TODA lente passaria verde.
    """
    bites = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "bites")).one()
    sessao.add(
        Mencao(
            fonte_id=bites.id, mes=MES, sentimento="neu",
            veiculo="Instagram", autor="deolhoemesteio",
        )
    )
    sessao.flush()

    saida = obter_opcoes_de_filtro(
        sessao=sessao, usuario=_QuemOlha(ve_diretorio=False), codigo="sociedade", mes="2026-06"
    )

    assert saida.autores == ["deolhoemesteio"]


def test_NENHUMA_LENTE_tem_fonte_interna_ativa(sessao):
    """A REGRA DO PRODUTO, dita pelo dono em 24/10/2026: "nada deve vir do CRM;
    as lentes de imprensa, mercado e institucional são exclusivamente de fontes
    externas de veículos de imprensa neste momento".

    OS KPIs REPUTACIONAIS SE MEDEM DE CLIPEI, BITES E APPROACH. As agendas do
    CRM ficam no CRM. Este teste é a regra escrita como conta: se alguém ligar
    uma fonte interna a uma lente, ele cai — e cai aqui, no lugar onde a regra
    está explicada, e não longe daqui numa nota que não bate.

    POR QUE ELE SUBSTITUIU UM TESTE MEU. Eu havia escrito o oposto: um teste que
    RELIGAVA a fonte `crm` para provar que a leitura ficava coerente nesse
    cenário. Defender o cenário é documentá-lo como caminho legítimo, e ele não
    é. O isolamento é que precisa estar claro.
    """
    internas_ligadas = sessao.execute(
        select(Lente.codigo, ScoreFonte.codigo)
        .join(ScoreFonte, ScoreFonte.lente_id == Lente.id)
        .where(ScoreFonte.interna.is_(True), ScoreFonte.ativo.is_(True))
    ).all()

    assert internas_ligadas == [], (
        "alguma lente voltou a ter fonte interna ativa: "
        f"{internas_ligadas}. Os KPIs Reputacionais se medem de Clipei, Bites e "
        "Approach; agenda de CRM fica no CRM."
    )


def test_a_FONTE_manda_e_nao_o_codigo_da_lente_na_lista_de_materias(
    sessao, institucional_de_junho, monkeypatch
):
    """A ORDEM DAS CONDIÇÕES, que a revisão do Codex pegou.

    A Institucional entrou em `LENTES_COM_VEICULO_E_TIER`, e isso tornou
    significativa a ordem em `materias_recentes`: o teste do CÓDIGO vinha antes
    do teste da FONTE. Uma lente que fosse interna E estivesse na constante
    receberia matéria de clipping enquanto série e painéis lessem o CRM — dois
    universos lado a lado, cada número certo no seu, e a tela sem nada dizendo
    que são diferentes.

    O CENÁRIO É FINGIDO AQUI, E DE PROPÓSITO. Religar a fonte `crm` no banco
    provaria o mesmo, mas escreveria no teste que aquele caminho é suportado — e
    ele não é (ver o teste acima). O que se prende aqui é a FORMA do código:
    quem responde é a procedência, não uma lista de códigos.
    """
    monkeypatch.setattr(repositorio_lentes, "lente_e_interna", lambda *_: True)

    bloco = _itens(sessao, codigo="institucional")

    assert bloco.dados == []
    assert "lê o CRM" in bloco.ficha.lacunas[0]
    #: E A LACUNA DIZ O NOME DA LENTE, não "A lente Institucional" fixo: o ramo
    #: é genérico, e qualquer lente que caia nele passa por ali.
    assert "Institucional" in bloco.ficha.lacunas[0]


def test_a_lente_QUE_NAO_E_CLIPPING_segue_sem_lista(sessao):
    """A contraprova: Clientes continua com o bloco vazio e a lacuna escrita.

    SEM ESTE TESTE, trocar a condição por algo que mostra demais (um `True`, ou
    todas as lentes) passaria verde — a Institucional acima ficaria certa e a
    regra, errada. Clientes não tem clipping na carga de verdade; a frase da
    ficha é a única coisa que explica o card vazio a quem o encontra.
    """
    bloco = _itens(sessao, codigo="clientes")

    assert bloco.dados == []
    assert bloco.ficha.lacunas


# -- drivers e riscos, e temas mais falados --------------------------------------


def test_drivers_e_riscos_agrega_por_atributo(sessao, imprensa_de_junho):
    dossie = _dossie(sessao)

    bloco = dossie.drivers_e_riscos
    assert bloco.tipo == "barras_100"
    por_rotulo = {linha["rotulo"]: linha for linha in bloco.dados}
    assert por_rotulo["Qualidade"] == {
        "rotulo": "Qualidade", "positivo": 2, "neutro": 1, "negativo": 0,
    }
    assert por_rotulo["Preço"] == {"rotulo": "Preço", "positivo": 0, "neutro": 1, "negativo": 2}


def test_drivers_e_riscos_mostra_os_SETE_pilares_mesmo_com_volume_desigual(sessao):
    """Atributo é vocabulário FECHADO — 7 pilares reputacionais, e não um
    ranking de cauda longa como tema ou veículo. Perder um pilar por ele ter
    menos matéria no mês (o `quantos=6` de antes) esconderia justamente o
    pilar menos falado, que é às vezes o próprio problema."""
    clipei = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "clipei")).one()
    pilares = [
        "Governança", "Eficiência Operacional e Qualidade", "Crescimento e Solidez Financeira",
        "Responsabilidade Social", "Responsabilidade Ambiental", "Prosperidade Compartilhada",
        "Inovação e Tecnologia",
    ]
    # O ÚLTIMO TEM UMA MATÉRIA SÓ — é o que um teto de 6 cortaria primeiro.
    for posicao, atributo in enumerate(pilares):
        for _ in range(len(pilares) - posicao):
            sessao.add(
                Mencao(
                    fonte_id=clipei.id, mes=MES, sentimento="neu",
                    tier="muito_relevante", atributo=atributo,
                )
            )
    sessao.flush()

    dossie = _dossie(sessao)

    assert {linha["rotulo"] for linha in dossie.drivers_e_riscos.dados} == set(pilares)


def test_temas_mais_falados_agrega_por_tema(sessao, imprensa_de_junho):
    dossie = _dossie(sessao)

    por_rotulo = {linha["rotulo"]: linha for linha in dossie.temas_mais_falados.dados}
    assert por_rotulo["Tarifa"] == {"rotulo": "Tarifa", "positivo": 2, "neutro": 1, "negativo": 0}
    assert por_rotulo["Obras"] == {"rotulo": "Obras", "positivo": 0, "neutro": 1, "negativo": 2}


def test_drivers_e_temas_respeitam_o_filtro(sessao, imprensa_de_junho):
    """Filtrar por Veículo A deixa só "Qualidade"/"Tarifa" nos dois blocos."""
    dossie = _dossie(sessao, veiculo="Veículo A")

    assert [linha["rotulo"] for linha in dossie.drivers_e_riscos.dados] == ["Qualidade"]
    assert [linha["rotulo"] for linha in dossie.temas_mais_falados.dados] == ["Tarifa"]


def test_a_institucional_passou_a_ler_MENCAO_e_nao_o_CRM(sessao):
    """A `0108` virou a lente do avesso, e o dossiê inteiro veio junto.

    ANTES: os blocos vinham vazios COM LACUNA DECLARADA — "a lente Institucional
    não tem atributo, ela lê o CRM" —, que é a frase honesta para um bloco de
    clipping numa lente que não é de clipping.

    AGORA ela É de clipping (a Clipei recortada por "Imprensa > Institucional"),
    e os mesmos blocos vêm vazios SEM lacuna: não há impedimento nenhum, só não
    há matéria ainda. A diferença importa na tela — lacuna é "não dá para
    responder aqui", vazio é "ninguém foi classificado ainda".

    E A FICHA NÃO NOMEIA MAIS O CRM. A procedência listava todas as fontes
    cadastradas da lente, inclusive a interna aposentada: a tela dizia que o
    dado vinha do "CRM dos Stakeholders" sobre um bloco em que ele não tem
    parte nenhuma.
    """
    dossie = obter_dossie(sessao=sessao, usuario=_QuemOlha(), codigo="institucional", mes="2026-06")

    assert dossie.drivers_e_riscos.dados == []
    assert dossie.drivers_e_riscos.ficha.lacunas == []
    assert dossie.temas_mais_falados.dados == []
    #: A LACUNA QUE SOBROU NÃO É SOBRE O CRM, e é por isso que ela fica: "os
    #: temas vêm do vocabulário de cada fornecedor, ainda não casado com o
    #: dicionário de assuntos" vale para TODA lente de menção, e agora esta é
    #: uma. O que tinha de sair era a lacuna que dizia que esta lente não tem
    #: atributo porque lê o CRM.
    lacunas = dossie.temas_mais_falados.ficha.lacunas
    assert all("não tem atributo" not in lacuna for lacuna in lacunas)
    assert any("vocabulário de cada fornecedor" in lacuna for lacuna in lacunas)

    assert "CRM" not in dossie.drivers_e_riscos.ficha.fonte
    assert "Clipei · imprensa institucional" in dossie.drivers_e_riscos.ficha.fonte


def test_veiculos_tier1_conta_so_quem_tem_materia_muito_relevante(sessao, imprensa_de_junho):
    """Veículo A tem duas matérias muito_relevante; Veículo B só tem relevante
    e menos_relevante — a conta de Tier 1 é dele só."""
    dossie = _dossie(sessao)
    kpi = next(k for k in dossie.kpis if k.rotulo == "Veículos Tier 1")
    assert kpi.valor == "1"


def test_veiculos_tier1_respeita_o_mesmo_filtro_da_tela(sessao, imprensa_de_junho):
    """Filtrar por Veículo B — que não tem matéria Tier 1 nenhuma — zera a
    conta: o KPI lê o MESMO recorte que o resto do dossiê, e não a base
    inteira por baixo dele."""
    dossie = _dossie(sessao, veiculo="Veículo B")
    kpi = next(k for k in dossie.kpis if k.rotulo == "Veículos Tier 1")
    assert kpi.valor == "0"


def test_a_evolucao_do_mercado_e_a_serie_de_barras_como_na_imprensa(sessao):
    """O gráfico Evolução do Mercado passou a ser o mesmo da Imprensa.

    ELE ERA O EVENTOGRAMA, e por uma premissa falsa: acreditava-se que a lente
    não tinha série mensal medida — a própria lacuna do bloco dizia isso. Tem.
    Medido na base:

        MERCADO    2026-08   144 pos / 61 neu / 11 neg  = 216
                   2026-09    63 pos / 35 neu / 13 neg  = 111
        IMPRENSA   os MESMOS dois meses (12.226 e 13.231)

    Então não há desvantagem de cobertura: as duas lentes cobrem o mesmo
    período.

    E NENHUM TESTE QUEBROU quando eu troquei — é o achado que este arquivo
    fecha. Ninguém afirmava qual gráfico a Evolução do Mercado desenhava, então
    trocá-lo passou pelos 2031 testes sem ser visto. Trocá-lo DE VOLTA também
    passaria.
    """
    clipei_investidores = sessao.scalars(
        select(ScoreFonte).where(ScoreFonte.codigo == "clipei_investidores")
    ).one()
    for sentimento in ("pos", "pos", "neg"):
        sessao.add(
            Mencao(
                fonte_id=clipei_investidores.id, mes=MES, sentimento=sentimento,
                tier="muito_relevante", veiculo="Valor Econômico",
            )
        )
    sessao.flush()

    dossie = obter_dossie(sessao=sessao, usuario=_QuemOlha(), codigo="mercado", mes="2026-06")

    #: O MESMO TIPO DA IMPRENSA, e é o que dá à tela as funções do gráfico: a
    #: coluna clicável que abre o mês, a legenda de sentimento e as cores.
    imprensa = obter_dossie(
        sessao=sessao, usuario=_QuemOlha(), codigo="imprensa", mes="2026-06"
    )
    assert dossie.evolucao.tipo == imprensa.evolucao.tipo == "barras_empilhadas"
    assert dossie.evolucao.titulo == imprensa.evolucao.titulo
    assert dossie.evolucao.legenda == imprensa.evolucao.legenda
    assert dossie.evolucao.cores == imprensa.evolucao.cores

    #: E DESENHA A SÉRIE PLANTADA, não uma lista de eventos.
    do_mes = next(
        linha for linha in dossie.evolucao.dados if linha["mes"] == f"{MES:%Y-%m}"
    )
    assert (do_mes["positivo"], do_mes["negativo"]) == (2, 1), do_mes


def test_a_conclusao_da_evolucao_do_mercado_fala_de_materia_e_nao_de_nota(sessao):
    """A FRASE TEM DE SER DA MESMA UNIDADE DO GRÁFICO, e esta é a parte da
    mudança que mais fácil passaria batido.

    O Mercado herdava `titulo_da_evolucao` — a frase do sinal mais forte do
    período, que fala da NOTA ("a nota subiu 21 pontos"). Isso era inofensivo
    enquanto ele desenhava o eventograma — a linha do tempo de fatos que era a
    Evolução dele, e que o dono do produto retirou da lente em 11/10/2026 —,
    porque ali não havia contagem com que a frase pudesse se confundir.

    Agora ele desenha contagem de matéria. Deixá-lo herdando a frase da nota
    traria de volta, exatamente nele, o defeito que a lista de exceções existe
    para evitar: duas unidades diferentes sem nada dizendo que são diferentes.
    """
    clipei_investidores = sessao.scalars(
        select(ScoreFonte).where(ScoreFonte.codigo == "clipei_investidores")
    ).one()
    sessao.add(
        Mencao(
            fonte_id=clipei_investidores.id, mes=MES, sentimento="pos",
            tier="muito_relevante", veiculo="Valor Econômico",
        )
    )
    sessao.flush()

    dossie = obter_dossie(sessao=sessao, usuario=_QuemOlha(), codigo="mercado", mes="2026-06")

    conclusao = dossie.evolucao.conclusao or ""
    assert "matéria" in conclusao, f"a frase não fala do que o gráfico desenha: {conclusao!r}"
    #: e NÃO fala de nota nem de ponto, que é a unidade do outro cartão
    for termo in ("nota", "ponto"):
        assert termo not in conclusao.lower(), (
            f"a frase mistura unidade com o gráfico de contagem: {conclusao!r}"
        )


def test_o_quadro_de_sinais_do_mercado_fala_da_serie_e_nao_dos_eventos(sessao):
    """ACHADO DE REVISÃO, e ele sobreviveu a duas mudanças sem ninguém ver.

    O quadro ao lado do gráfico da Evolução (`sinais_da_evolucao`) é alimentado
    pelos sinais marcados com `Secao.EVOLUCAO`. No Mercado, esses sinais vinham
    de `detectar_nos_eventos` — porque o eventograma ocupava o lugar do gráfico.

    QUANDO O GRÁFICO VIROU SÉRIE e o eventograma saiu da tela, os sinais ficaram:
    o quadro narrava em texto, embaixo de um gráfico de barras de matérias, os
    fatos que a tela deixou de desenhar. Nenhum dos 2036 testes pegou.

    O QUE ESTE TESTE PRENDE: o quadro não pode citar evento, e a lente tem de ter
    sinal de série como a Imprensa. Se alguém devolver os detectores de evento à
    seção EVOLUÇÃO, isto cai.
    """
    clipei_investidores = sessao.scalars(
        select(ScoreFonte).where(ScoreFonte.codigo == "clipei_investidores")
    ).one()
    for sentimento in ("neg", "neg", "neg", "pos"):
        sessao.add(
            Mencao(
                fonte_id=clipei_investidores.id, mes=MES, sentimento=sentimento,
                tier="muito_relevante", veiculo="Valor Econômico",
            )
        )

    #: DOIS EVENTOS, UM DE CADA TIPO, e é isto que torna o teste decisivo.
    #:
    #: Sem evento nenhum no banco, a asserção "o quadro não cita evento" passaria
    #: por VACUIDADE — não haveria o que citar. Com os dois, ela prova que o
    #: quadro os ignora de propósito, e a outra metade prova que o painel de
    #: rating continua mostrando o que é dele.
    sessao.add(
        EventoMercado(
            data=MES, tipo="governanca", texto="Vazamento do Termo de Acordo",
            efeito="pressiona",
        )
    )
    sessao.add(
        EventoMercado(
            data=MES, tipo="rating", agencia="S&P", nota_anterior="B+",
            nota_nova="B", perspectiva="negativa", texto="S&P rebaixa para B",
            efeito="pressiona",
        )
    )
    sessao.flush()

    mercado = obter_dossie(sessao=sessao, usuario=_QuemOlha(), codigo="mercado", mes="2026-06")

    #: NENHUMA FRASE DO QUADRO CITA UM EVENTO. Os textos dos eventos do
    #: eventograma são frases de relatório ("Vazamento do Termo de Acordo",
    #: "Aumento de capital de até R$ 2,1 bi"); nenhuma delas tem lugar num
    #: quadro que explica um gráfico de contagem de matérias.
    quadro = " ".join(mercado.sinais_da_evolucao)
    for texto_de_evento in ("Vazamento", "Aumento de capital", "Brazil Week", "Copasa"):
        assert texto_de_evento not in quadro, (
            f"o quadro da evolução cita o eventograma removido: {quadro!r}"
        )

    #: E O RATING CONTINUA, porque o painel dele existe. O conserto não podia
    #: levar os eventos embora de onde eles ainda são desenhados.
    painel_de_rating = next(
        painel for painel in mercado.paineis if painel.subtipo == "rating"
    )
    assert painel_de_rating.dados, "a trajetória de rating ficou vazia"


@pytest.mark.parametrize("codigo", ["imprensa", "mercado"])
def test_a_linha_da_materia_leva_para_a_materia(sessao, codigo):
    """CLICAR NA LINHA ABRE A MATÉRIA, e o endereço NÃO é uma coluna.

    Pedido do dono do produto: "ao clicar na matéria abre a página, assim como
    acontece em Sociedade digital... não precisa trazer o link na página, apenas
    que o registro seja clicável".

    É a mesma escolha que a Sociedade já fazia, e o motivo está escrito lá: o
    endereço sai da grade e vira o DESTINO da linha — o valor continua em
    `dados`, mas não em `colunas`. Uma coluna "Link" gastaria largura numa tabela
    de seis colunas para mostrar uma URL que ninguém lê.

    MEDIDO antes de ligar: 100% das menções têm link nas três lentes — 25.457 na
    Imprensa, 327 no Mercado, 2.842 na Sociedade. E as cinco linhas que a lista
    mostra em setembro têm texto e link nas duas. Nenhuma linha fica sem destino.

    A CONSULTA JÁ TRAZIA O CAMPO: é a mesma `materias_recentes` que serve a
    Sociedade, e só a montagem da Imprensa/Mercado o descartava.
    """
    fonte = "clipei" if codigo == "imprensa" else "clipei_investidores"
    score_fonte = sessao.scalars(
        select(ScoreFonte).where(ScoreFonte.codigo == fonte)
    ).one()
    sessao.add(
        Mencao(
            fonte_id=score_fonte.id, mes=MES, sentimento="neg",
            tier="muito_relevante", veiculo="Valor Econômico",
            titulo_texto="CPI da Aegea em Gravataí",
            link="https://exemplo.com.br/cpi-da-aegea",
        )
    )
    sessao.flush()

    #: O DESTINO DA LINHA é declarado, e é o que torna a linha clicável.
    assert _itens(sessao, codigo=codigo).coluna_do_link == "link"

    #: O VALOR VIAJA NOS DADOS...
    linha = next(
        linha for linha in _itens(sessao, codigo=codigo).dados
        if linha.get("link") == "https://exemplo.com.br/cpi-da-aegea"
    )
    assert linha["veiculo"] == "Valor Econômico"

    #: ...E NÃO NA GRADE. Esta é a metade do pedido que se perde fácil: sem ela,
    #: alguém "completa" a tabela acrescentando a coluna, e a URL volta a ocupar
    #: largura na tela.
    assert "link" not in [coluna.chave for coluna in _itens(sessao, codigo=codigo).colunas]


def test_a_sociedade_continua_com_a_lista_dela_e_tambem_clicavel(sessao):
    """A mudança não mexeu na Sociedade, que já era assim — e é a referência.

    Vale o teste porque ela é o PADRÃO que o pedido citou: se alguém unificar as
    duas montagens algum dia, as duas têm de continuar com o destino na linha.
    """
    itens = _itens(sessao, codigo="sociedade")

    assert itens.coluna_do_link == "link"
    assert "link" not in [coluna.chave for coluna in itens.colunas]


@pytest.mark.parametrize(
    ("codigo", "fonte"),
    [("mercado", "clipei_investidores"), ("institucional", "clipei_institucional")],
)
def test_as_tres_de_clipping_tem_O_MESMO_onde_esta_a_causa(sessao, codigo, fonte):
    """As cinco abas da Imprensa, nas três lentes de clipping — Jornalista
    inclusa desde 24/10/2026, por paridade literal pedida pelo dono do produto.

    A PREMISSA QUE BARRAVA AS DUAS ERA FALSA, e é por isso que elas entraram em
    etapas. O comentário de `DIMENSOES_POR_LENTE` dizia das duas: "a fonte é
    estudo e agenda, não menção ingerida. Rodar os cortes devolveria zero, e
    zero numa tela se lê como 'não houve'". Era falso para o Mercado desde
    sempre (327 menções, quatro dimensões 100% preenchidas) e deixou de valer
    para a Institucional na `0111`/`0112`, que a fizeram clipping.

    A ABA DO JORNALISTA VEM VAZIA NAS TRÊS, e isso é verdade sobre o dado, não
    sobre a lente: a Imprensa tem 25.457 menções e ZERO autores. A aba dela
    sempre existiu por decisão de produto (é a declaração que protege o nome do
    autor na Base — ver `nomeia_o_diretorio`), não por ter linha. O teste de
    antes exigia "nenhuma aba vazia" como regra geral, e essa regra nunca valeu
    para a Imprensa; aqui ela vale para as quatro abas que têm dado, e a do
    Jornalista é conferida pelo que ela de fato é.
    """
    clipei_da_lente = sessao.scalars(
        select(ScoreFonte).where(ScoreFonte.codigo == fonte)
    ).one()
    sessao.add(
        Mencao(
            fonte_id=clipei_da_lente.id, mes=MES, sentimento="pos",
            tier="muito_relevante", veiculo="Valor Econômico",
            tema_texto="Governança", atributo="1. Governança", uf="SP",
        )
    )
    sessao.flush()

    dossie = obter_dossie(sessao=sessao, usuario=_QuemOlha(), codigo=codigo, mes="2026-06")

    recortes = [bloco.recorta for bloco in dossie.onde_esta_a_causa]
    assert recortes == ["tema", "atributo", "veiculo", "uf", "autor"], recortes
    #: E NENHUMA DAS QUATRO COM DADO VEM VAZIA: uma aba sem linha se lê como
    #: "não houve", e era o argumento do comentário original. Se elas vierem sem
    #: linha, a mudança produziu exatamente o que ela queria evitar.
    com_dado = [bloco for bloco in dossie.onde_esta_a_causa if bloco.recorta != "autor"]
    for bloco in com_dado:
        assert bloco.dados, f"a aba {bloco.recorta} veio vazia"

    #: E A ABA DO JORNALISTA VEM, VAZIA — o oposto do que esta linha afirmava
    #: até 24/10/2026 ("o Jornalista não entra, e é a única diferença com a
    #: Imprensa"). Vazia é o estado correto dela enquanto a carga não trouxer
    #: autor: a Imprensa está assim desde o começo.
    jornalista = next(b for b in dossie.onde_esta_a_causa if b.recorta == "autor")
    assert jornalista.dados == []


def test_materias_recentes_sobe_o_teto_quando_ha_recorte(sessao):
    """Clicar num veículo do placar de clima precisa mostrar TODAS as
    matérias por trás daquele saldo, não só a amostra de 15 — ver
    `TETO_DE_MATERIAS_FILTRADO`."""
    clipei = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "clipei")).one()
    for _ in range(20):
        sessao.add(
            Mencao(fonte_id=clipei.id, mes=MES, sentimento="pos", veiculo="Veículo Único")
        )
    sessao.flush()

    assert len(_itens(sessao).dados) == 15

    assert len(_itens(sessao, veiculo="Veículo Único").dados) == 20


# =============================================================================
# o recorte pelas dimensões do padrão Aegea
# =============================================================================
#
# EU ABRI UMA PORTA QUE NÃO LEVAVA A LUGAR NENHUM: o endpoint de opções passou a
# oferecer perfil do autor, UF, subtema e autor, e `FiltroDeMencoes` só conhecia
# tier, veículo, atributo e tema. A tela ofereceria a escolha e o servidor
# devolveria o mês inteiro, sem recorte e sem erro — a pior forma de não
# funcionar, porque parece ter funcionado.
#
# O RECORTE TEM DE CHEGAR À NOTA, e não só à lista: é o que o pacote chama de
# nível 3, e é a pergunta "quanto este pedaço pesa no número". Um filtro que
# muda a lista e não muda a nota responde outra coisa.


@pytest.fixture
def sociedade_de_junho(sessao):
    """Menções de rede em junho, variadas nas dimensões que a carga trouxe.

    O AGREGADO VAI JUNTO, pela mesma razão do fixture da imprensa: o caminho SEM
    filtro lê `score_mes_fonte`, e sem ele a nota viria nula mesmo com menções no
    banco.
    """
    bites = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "bites")).one()
    #: A GRAFIA CURTA das duas concessionárias, para a linha caber: o nome
    #: completo não muda nada do que estes testes provam.
    rio, holding = "Águas do Rio", "Aegea Holding"
    agua, obra = "Falta de água", "Obra atrasada"
    linhas = [
        # perfil, uf, tema, subtema, autor, sentimento, empresa
        ("Figura pública", "RJ", "Abastecimento", agua, "@deputado", "neg", rio),
        ("Figura pública", "SP", "Obras", obra, "@vereadora", "pos", holding),
        ("Cidadão", "RJ", "Abastecimento", agua, "@vizinho", "neg", rio),
        ("Cidadão", "RJ", "Abastecimento", agua, "@vizinho", "pos", holding),
        ("Cidadão", "SP", "Obras", obra, "@outro", "pos", holding),
        ("Cidadão", "SP", "Obras", obra, "@outro", "pos", holding),
    ]
    for perfil, uf, tema, subtema, autor, sentimento, empresa in linhas:
        sessao.add(
            Mencao(
                fonte_id=bites.id,
                mes=MES,
                sentimento=sentimento,
                perfil_autor=perfil,
                uf=uf,
                #: O TEMA É A PRIMEIRA DIMENSÃO PRIORITÁRIA DO PACOTE nesta
                #: lente, e o fixture nascera sem ele. Dois temas, cada um com o
                #: seu subtema: é o que faz a aba de tema ter o que mostrar e a
                #: descida tema → subtema significar algo.
                tema_texto=tema,
                subtema=subtema,
                autor=autor,
                veiculo="Instagram",
                unidade_texto=empresa,
            )
        )

    por_sentimento: dict[str, int] = {}
    for _perfil, _uf, _tema, _subtema, _autor, sentimento, _empresa in linhas:
        por_sentimento[sentimento] = por_sentimento.get(sentimento, 0) + 1
    for sentimento, mencoes in por_sentimento.items():
        sessao.add(
            ScoreMesFonte(
                fonte_id=bites.id,
                mes=MES,
                sentimento=sentimento,
                tier="",
                mencoes=mencoes,
                soma_log=mencoes * peso_do_engajamento(None),
                soma_engajamento=0,
                soma_cargo=mencoes * peso_do_cargo(None),
            )
        )
    sessao.flush()
    return linhas


def _da_sociedade(sessao, **filtro):
    return obter_dossie(
        sessao=sessao, usuario=_QuemOlha(), codigo="sociedade", mes="2026-06", **filtro
    )


def test_o_recorte_por_PERFIL_muda_a_nota_da_lente(sessao, sociedade_de_junho):
    """Quatro positivas e duas negativas no mês dão nota 67. O recorte das duas
    figuras públicas — uma negativa e uma positiva — dá 50."""
    inteiro = _da_sociedade(sessao)
    recortado = _da_sociedade(sessao, perfil_autor="Figura pública")

    assert inteiro.nota == 67
    assert inteiro.recorte_filtrado is False
    assert recortado.nota == 50
    assert recortado.recorte_filtrado is True


def test_o_recorte_por_UF_por_SUBTEMA_e_por_AUTOR_tambem_recorta(sessao, sociedade_de_junho):
    #: RJ: duas negativas e uma positiva -> 33. "Obra atrasada": três positivas
    #: -> 100. "@vizinho": uma de cada -> 50.
    assert _da_sociedade(sessao, uf="RJ").nota == 33
    assert _da_sociedade(sessao, subtema="Obra atrasada").nota == 100
    assert _da_sociedade(sessao, autor="@vizinho").nota == 50


def test_DOIS_recortes_ao_mesmo_tempo_se_acumulam(sessao, sociedade_de_junho):
    """É o empilhamento que o pacote pede no nível 3: escolher uma UF e, DENTRO
    dela, um perfil. Os dois valem juntos, e não o último."""
    so_uf = _da_sociedade(sessao, uf="RJ")
    uf_e_perfil = _da_sociedade(sessao, uf="RJ", perfil_autor="Figura pública")

    assert so_uf.nota == 33
    #: Em RJ, a única figura pública é a negativa: nota 0.
    assert uf_e_perfil.nota == 0


def test_o_recorte_que_nao_casa_com_nada_NAO_devolve_o_mes_inteiro(sessao, sociedade_de_junho):
    """O QUE ESTE TESTE PROTEGE é o modo de falhar silencioso: um filtro que o
    servidor não conhece é ignorado, e a tela mostra o mês inteiro como se fosse
    o recorte. Zero menções é uma resposta; o mês todo é uma mentira."""
    vazio = _da_sociedade(sessao, uf="AC")

    assert vazio.nota is None
    assert vazio.ausencia is not None


# =============================================================================
# a navegação pelos três níveis: clicar num painel recorta a tela
# =============================================================================
#
# O DONO DO PRODUTO FOI À TELA E NÃO ACHOU COMO DESCER OS NÍVEIS. O recorte
# funcionava — a barra de filtros aplica, o servidor recalcula, a nota muda —, mas
# a barra é um SELETOR: quem olha um painel e vê "Saneamento básico" com 60% de
# negativas tenta clicar NELE, não procurar o mesmo nome num campo suspenso.
#
# NA IMPRENSA ISSO JÁ EXISTIA: a rosca de tier e o ranking de veículos são
# clicáveis e recortam a tela inteira. Os painéis das outras lentes não eram, e o
# que faltava para serem é o servidor DIZER qual dimensão cada painel representa
# — sem isso a tela recebe barras com rótulos e não sabe que filtro aplicar.
#
# E A EMPRESA CITADA NÃO ESTAVA NO RECORTE: o painel de concessionárias é a
# terceira dimensão prioritária do pacote, e clicar nele não tinha para onde ir.


def test_cada_painel_DIZ_a_dimensao_que_ele_recorta(sessao, sociedade_de_junho):
    """É o que permite a tela ligar um clique a um filtro sem adivinhar pelo
    título do painel — e o título é a frase de um detector, que muda com o dado."""
    dossie = _da_sociedade(sessao)

    por_titulo = {painel.titulo: painel.recorta for painel in dossie.paineis}
    assert por_titulo["Temas × sentimento"] == "tema"
    assert por_titulo["Concessionárias com maior repercussão"] == "empresa"


def test_o_recorte_por_EMPRESA_muda_a_nota(sessao, sociedade_de_junho):
    """A empresa citada é a terceira dimensão prioritária do pacote, e era a
    única dos dois painéis da lente sem lugar no filtro: clicar na barra de uma
    concessionária não tinha para onde ir."""
    de_uma = _da_sociedade(sessao, empresa="Águas do Rio")

    assert de_uma.recorte_filtrado is True
    #: As duas menções de Águas do Rio no fixture são negativas.
    assert de_uma.nota == 0


def test_a_empresa_entra_nas_opcoes_de_filtro(sessao, sociedade_de_junho):
    opcoes = obter_opcoes_de_filtro(
        sessao=sessao, usuario=_QuemOlha(), codigo="sociedade", mes="2026-06"
    )

    assert "Águas do Rio" in opcoes.empresas


def test_todas_as_empresas_entram_no_filtro_mesmo_com_mais_de_20(sessao):
    """`_concessionarias` cortava em 20 pelo volume — uma empresa pouco citada
    (a holding, por exemplo) nunca chegava do servidor, e a busca do filtro
    nunca a achava porque ela nem estava na lista. Sem limite agora: 25
    empresas distintas, a menos citada de todas incluída."""
    clipei = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "clipei")).one()
    for i in range(24):
        for _ in range(2):
            unidade = f"Empresa {i:02d}"
            sessao.add(Mencao(fonte_id=clipei.id, mes=MES, sentimento="neu", unidade_texto=unidade))
    #: A 25ª, com UMA menção só — a menos citada de todas, a que o limite
    #: antigo (por volume, decrescente) sempre deixava de fora.
    sessao.add(Mencao(fonte_id=clipei.id, mes=MES, sentimento="neu", unidade_texto="Aegea Holding"))

    opcoes = obter_opcoes_de_filtro(
        sessao=sessao, usuario=_QuemOlha(), codigo="imprensa", mes="2026-06"
    )

    assert len(opcoes.empresas) == 25
    assert "Aegea Holding" in opcoes.empresas


def test_o_painel_da_IMPRENSA_tambem_diz_o_que_recorta(sessao, imprensa_de_junho):
    """O contrapeso, e ele corrige uma premissa minha: a Imprensa NÃO tem painel
    de temas — os dois dela são o tier do veículo e a matriz de jornalistas.

    O TIER RECORTA, a matriz não: ela é uma matriz de prioridade de pessoas, com
    duas coordenadas e sem uma dimensão de menção para filtrar. Painel que não
    recorta nada diz `None`, e a tela não o torna clicável — o que é melhor que
    um clique que não faz nada.
    """
    dossie = _dossie(sessao)

    por_titulo = {painel.titulo: painel.recorta for painel in dossie.paineis}
    assert por_titulo["Tier do veículo × sentimento"] == "tier"
    assert por_titulo["Matriz de relacionamento com jornalistas"] is None


# =============================================================================
# "Onde está a causa": uma aba por dimensão útil
# =============================================================================
#
# OS DOIS PAINÉIS NÃO BASTAM, e isto foi medido: o pacote declara oito dimensões
# prioritárias para a Sociedade digital — tema, subtema, empresa citada, rede,
# perfil do autor, autor, fonte e UF — e a tela desenhava duas. As outras seis só
# existiam no seletor da barra, que é onde se ESCOLHE um recorte, não onde se
# DESCOBRE qual deles explica o mês.
#
# O PACOTE PEDE ABAS (FRONTEND §3): "abas das dimensões úteis (máx. 6 visíveis +
# mais)". É a mesma pergunta — "onde está a causa" — feita por vários cortes, e
# trocar de aba é a navegação que faltava.
#
# TUDO NO MESMO PEDIDO, e isto foi medido antes de decidir: as seis consultas
# levam 109 ms juntas no mês mais cheio (6.932 menções). Um endpoint por aba
# custaria um estado de carregamento por clique e um segundo caminho de dados
# para a mesma conta.
#
# "ÚTIL" É O CRITÉRIO DO PACOTE: pelo menos dois valores distintos não nulos, e
# nulos abaixo de 60%. Uma dimensão em que quase ninguém classificou não é uma
# causa: é uma lacuna de dado, e a ficha do bloco é quem conta isso.


def test_a_causa_vem_com_uma_aba_por_dimensao_util(sessao, sociedade_de_junho):
    dossie = _da_sociedade(sessao)

    chaves = [bloco.recorta for bloco in dossie.onde_esta_a_causa]
    #: A ORDEM É A DO PACOTE para esta lente: o assunto primeiro, depois quem
    #: fala, depois onde.
    assert chaves[0] == "tema"
    assert "subtema" in chaves
    assert "perfil_autor" in chaves
    assert "uf" in chaves
    assert "autor" in chaves


def test_a_dimensao_de_UM_VALOR_SO_CONTINUA_sendo_aba(sessao, sociedade_de_junho):
    """A FILEIRA DE ABAS É A MESMA EM TODO MÊS — decisão do dono do produto, e ela
    substitui as "dimensões úteis" do pacote.

    Antes eu escondia a dimensão de um valor só, com o argumento de que uma barra
    de 100% não informa nada. O argumento continua verdadeiro e a conclusão era
    errada: no fixture a rede é só Instagram, e num mês com duas redes a aba
    apareceria — uma aba que vai e volta se lê como tela quebrada. A barra de 100%
    custa uma linha; a fileira instável custa a confiança na tela."""
    dossie = _da_sociedade(sessao)

    assert "veiculo" in [bloco.recorta for bloco in dossie.onde_esta_a_causa]


def test_a_dimensao_SEM_DADO_NENHUM_e_uma_aba_VAZIA(sessao):
    """O CASO QUE O DONO DO PRODUTO ENCONTROU, e que mudou a regra: ele abriu
    junho/2026 pelo ponto da Jornada e disse "não tenho a opção de tema como
    aparece nos demais meses".

    O DADO EXPLICA: até maio só a Approach entregava, e o tema vinha em 97% a 100%
    dos itens; em junho a Bites entra com 4.973 posts sem tema, o tema cai para
    28% do mês e a aba saía pelo critério do pacote (nulo abaixo de 60%).

    A DECISÃO: as mesmas abas em todo mês, e a que não tem dado fica VAZIA — com a
    ficha dizendo que a fonte não classificou. Um quadro em branco com uma frase é
    um fato sobre a fonte; uma aba que desaparece é uma tela quebrada."""
    bites = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "bites")).one()
    for i in range(10):
        sessao.add(
            Mencao(
                fonte_id=bites.id,
                mes=MES,
                sentimento="neg",
                #: NENHUMA com subtema, e a UF em todas.
                uf="RJ" if i % 2 else "SP",
                perfil_autor="Cidadão",
            )
        )
    sessao.add(
        ScoreMesFonte(
            fonte_id=bites.id, mes=MES, sentimento="neg", tier="", mencoes=10,
            soma_log=10 * peso_do_engajamento(None), soma_engajamento=0,
            soma_cargo=10 * peso_do_cargo(None),
        )
    )
    sessao.flush()

    dossie = _da_sociedade(sessao)
    por_chave = {bloco.recorta: bloco for bloco in dossie.onde_esta_a_causa}

    #: A ABA EXISTE, mesmo sem um único valor.
    do_subtema = por_chave["subtema"]
    assert do_subtema.dados == []
    #: E DIZ POR QUÊ, na ficha — é o que separa "a fonte não mandou" de "não
    #: houve".
    assert any("não classificou subtema" in frase for frase in do_subtema.ficha.lacunas)

    #: A QUE TEM DADO segue com as linhas dela.
    assert {linha["rotulo"] for linha in por_chave["uf"].dados} == {"RJ", "SP"}


def test_cada_aba_traz_as_linhas_e_o_que_ela_recorta(sessao, sociedade_de_junho):
    """A aba é um bloco como os outros: linhas com sentimento, ficha de
    procedência e a dimensão que um clique aplica."""
    dossie = _da_sociedade(sessao)
    da_uf = next(b for b in dossie.onde_esta_a_causa if b.recorta == "uf")

    assert da_uf.tipo == "barras_100"
    assert {linha["rotulo"] for linha in da_uf.dados} == {"RJ", "SP"}
    assert da_uf.ficha.origem
    #: RJ tem duas negativas e uma positiva no fixture.
    do_rio = next(linha for linha in da_uf.dados if linha["rotulo"] == "RJ")
    assert do_rio["negativo"] == 2
    assert do_rio["positivo"] == 1


def test_a_causa_respeita_o_recorte_ativo(sessao, sociedade_de_junho):
    """DENTRO DO RECORTE, e é isto que faz o terceiro nível existir: com uma UF
    escolhida, as abas passam a mostrar o que explica AQUELA UF — é descer um
    nível, e não olhar o mês inteiro de outro jeito."""
    inteiro = _da_sociedade(sessao)
    no_rio = _da_sociedade(sessao, uf="RJ")

    do_perfil_inteiro = next(b for b in inteiro.onde_esta_a_causa if b.recorta == "perfil_autor")
    do_perfil_no_rio = next(b for b in no_rio.onde_esta_a_causa if b.recorta == "perfil_autor")

    #: No mês há duas figuras públicas; no Rio, uma só.
    das_figuras_inteiro = next(
        linha for linha in do_perfil_inteiro.dados if linha["rotulo"] == "Figura pública"
    )
    das_figuras_no_rio = next(
        linha for linha in do_perfil_no_rio.dados if linha["rotulo"] == "Figura pública"
    )
    assert das_figuras_inteiro["negativo"] + das_figuras_inteiro["positivo"] == 2
    assert das_figuras_no_rio["negativo"] + das_figuras_no_rio["positivo"] == 1


# =============================================================================
# os achados da revisão desta etapa
# =============================================================================


def test_a_aba_de_tema_usa_o_MESMO_rotulo_do_painel(sessao):
    """ACHADO DE REVISÃO (alta). O painel "Temas × sentimento" agrupa por
    `coalesce(Tema.nome, Mencao.tema_texto)` — o nome do dicionário do CRM vence
    a grafia do fornecedor. A aba de tema agrupava por `Mencao.tema_texto` cru.

    O ESTRAGO ERA DUPLO, e os dois lados aparecem na mesma tela: painel e aba
    mostrariam rótulos diferentes para o mesmo mês, e clicar no rótulo
    normalizado do painel mandaria `?tema=Saneamento básico` para um dado cuja
    grafia é "SAN BASICO" — nenhuma menção encontrada, num clique numa barra
    visível."""
    bites = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "bites")).one()
    do_dicionario = sessao.scalars(select(Tema).limit(1)).one()
    for sentimento in ("neg", "neg", "pos"):
        sessao.add(
            Mencao(
                fonte_id=bites.id,
                mes=MES,
                sentimento=sentimento,
                #: A GRAFIA DO FORNECEDOR, com o tema do dicionário ao lado.
                tema_texto="SAN BASICO",
                tema_id=do_dicionario.id,
                uf="RJ",
                perfil_autor="Cidadão",
            )
        )
    sessao.add(
        Mencao(
            fonte_id=bites.id,
            mes=MES,
            sentimento="pos",
            tema_texto="Outro assunto",
            uf="SP",
            perfil_autor="Cidadão",
        )
    )
    sessao.add(
        ScoreMesFonte(
            fonte_id=bites.id, mes=MES, sentimento="neg", tier="", mencoes=2,
            soma_log=2 * peso_do_engajamento(None), soma_engajamento=0,
            soma_cargo=2 * peso_do_cargo(None),
        )
    )
    sessao.add(
        ScoreMesFonte(
            fonte_id=bites.id, mes=MES, sentimento="pos", tier="", mencoes=2,
            soma_log=2 * peso_do_engajamento(None), soma_engajamento=0,
            soma_cargo=2 * peso_do_cargo(None),
        )
    )
    sessao.flush()

    dossie = _da_sociedade(sessao)
    da_aba = next(bloco for bloco in dossie.onde_esta_a_causa if bloco.recorta == "tema")
    do_painel = next(painel for painel in dossie.paineis if painel.recorta == "tema")

    rotulos_da_aba = {linha["rotulo"] for linha in da_aba.dados}
    rotulos_do_painel = {linha["rotulo"] for linha in do_painel.dados}
    assert rotulos_da_aba == rotulos_do_painel
    assert do_dicionario.nome in rotulos_da_aba


def test_o_recorte_por_tema_ACHA_o_que_o_rotulo_normalizado_nomeia(sessao):
    """A outra metade do mesmo achado: o filtro comparava só `tema_texto`, então
    o rótulo que a tela mostra (o do dicionário) não encontrava as menções cuja
    grafia crua é outra. Um clique que devolve "nenhuma menção" numa barra que
    acabou de mostrar três é o pior resultado possível."""
    bites = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "bites")).one()
    do_dicionario = sessao.scalars(select(Tema).limit(1)).one()
    for sentimento in ("neg", "neg"):
        sessao.add(
            Mencao(
                fonte_id=bites.id, mes=MES, sentimento=sentimento,
                tema_texto="SAN BASICO", tema_id=do_dicionario.id,
            )
        )
    sessao.add(
        ScoreMesFonte(
            fonte_id=bites.id, mes=MES, sentimento="neg", tier="", mencoes=2,
            soma_log=2 * peso_do_engajamento(None), soma_engajamento=0,
            soma_cargo=2 * peso_do_cargo(None),
        )
    )
    sessao.flush()

    pelo_nome_do_dicionario = _da_sociedade(sessao, tema=do_dicionario.nome)

    assert pelo_nome_do_dicionario.recorte_filtrado is True
    #: Duas negativas: a nota do recorte é zero, e NÃO a ausência.
    assert pelo_nome_do_dicionario.nota == 0
    assert pelo_nome_do_dicionario.ausencia is None


def test_a_aba_de_JORNALISTA_respeita_ve_diretorio(sessao, imprensa_de_junho):
    """ACHADO DE REVISÃO (alta). A matriz de jornalistas e os sinais que nomeiam
    jornalista saem do payload de quem não tem `ve_diretorio` — e a aba "Jornalista"
    da Imprensa publicava os mesmos nomes por outra porta.

    E A DA SOCIEDADE CONTINUA: lá o autor é o perfil de rede que veio DENTRO da
    menção, não cadastro de terceiro — é o mesmo dado que o indicador "Autor mais
    negativo" já publica. A distinção é a que `nomeia_o_diretorio` faz, e ela é
    por lente, não por nome de coluna."""
    bites = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "bites")).one()
    clipei = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "clipei")).one()
    #: A IMPRENSA PRECISA DE AUTOR NA MAIORIA DAS MENÇÕES para a aba existir: o
    #: critério do pacote exige nulo abaixo de 60%, e o fixture da imprensa traz
    #: seis matérias sem autor. Oito com autor passam das seis sem.
    for nome in ("Repórter A",) * 5 + ("Repórter B",) * 3:
        sessao.add(
            Mencao(
                fonte_id=clipei.id, mes=MES, sentimento="neg", autor=nome,
                tier="relevante", veiculo="Veículo A", atributo="Qualidade",
                tema_texto="Tarifa",
            )
        )
    sessao.flush()

    de_quem_ve = obter_dossie(
        sessao=sessao, usuario=_QuemOlha(ve_diretorio=True), codigo="imprensa", mes="2026-06"
    )
    de_quem_nao_ve = obter_dossie(
        sessao=sessao, usuario=_QuemOlha(ve_diretorio=False), codigo="imprensa", mes="2026-06"
    )

    assert "autor" in [bloco.recorta for bloco in de_quem_ve.onde_esta_a_causa]
    assert "autor" not in [bloco.recorta for bloco in de_quem_nao_ve.onde_esta_a_causa]
    #: E AS OUTRAS ABAS FICAM: esconder a lente inteira para proteger um nome
    #: seria pagar com a tela toda por uma coluna.
    assert "tema" in [bloco.recorta for bloco in de_quem_nao_ve.onde_esta_a_causa]
    _ = bites


def test_a_ficha_da_aba_diz_QUANTO_do_mes_o_campo_cobre(sessao):
    """O aviso âmbar que eu havia criado (uma lista de dimensões ausentes, no pé
    do cartão) SAIU: com a aba sempre presente, o lugar certo da informação é a
    ficha DELA — ali ela não concorre com a navegação, e não há como ler a aba sem
    ter a frase a um clique.

    E A FRASE IMPORTA MESMO QUANDO A ABA TEM LINHAS: um corte que cobre 2 de 10
    itens desenha barras que somam 100% de um décimo do mês."""
    bites = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "bites")).one()
    for i in range(10):
        sessao.add(
            Mencao(
                fonte_id=bites.id,
                mes=MES,
                sentimento="neg" if i % 2 else "pos",
                #: O tema em 2 de 10 — a proporção da planilha real, arredondada.
                tema_texto=("Abastecimento" if i == 0 else "Obras") if i < 2 else None,
                uf="RJ" if i % 2 else "SP",
                perfil_autor="Cidadão",
            )
        )
    for sentimento, quantas in (("neg", 5), ("pos", 5)):
        sessao.add(
            ScoreMesFonte(
                fonte_id=bites.id, mes=MES, sentimento=sentimento, tier="", mencoes=quantas,
                soma_log=quantas * peso_do_engajamento(None), soma_engajamento=0,
                soma_cargo=quantas * peso_do_cargo(None),
            )
        )
    sessao.flush()

    dossie = _da_sociedade(sessao)
    do_tema = next(b for b in dossie.onde_esta_a_causa if b.recorta == "tema")

    #: A ABA TEM OS DOIS TEMAS...
    assert {linha["rotulo"] for linha in do_tema.dados} == {"Abastecimento", "Obras"}
    #: ...E A FICHA DIZ DE QUE PEDAÇO DO MÊS ELES FALAM.
    assert any("2 das 10" in frase for frase in do_tema.ficha.lacunas)


def test_o_bloco_dos_TEMAS_MAIS_FALADOS_recorta_por_tema(sessao, sociedade_de_junho):
    """PEDIDO DO DONO DO PRODUTO: "Temas mais falados seria ter um modal aqui tb".
    Era o único gráfico da tela em que a barra não levava a lugar nenhum."""
    dossie = _da_sociedade(sessao)

    assert dossie.temas_mais_falados.recorta == "tema"


def test_DENTRO_de_um_tema_a_primeira_aba_e_o_SUBTEMA(sessao, sociedade_de_junho):
    """A OUTRA METADE DO PEDIDO: "e uma aba com os sub temas".

    ELA JÁ FUNCIONAVA, e vale dizer por quê, porque o motivo é frágil se ninguém
    o escrever: o subtema chega em 28% das menções do mês e por isso NÃO é aba do
    mês — mas a presença de cada dimensão é medida DENTRO do recorte ativo, e
    quem classifica o tema classifica o subtema (as duas colunas vêm da mesma
    fonte). Dentro de um tema, o subtema está em quase tudo, e entra."""
    #: DOIS SUBTEMAS DENTRO DO TEMA, porque um valor só não explica nada e é
    #: corretamente excluído — o fixture nasceu com "Falta de água" nas três
    #: menções de Abastecimento. No dado real são vários por tema.
    bites = sessao.scalars(select(ScoreFonte).where(ScoreFonte.codigo == "bites")).one()
    sessao.add(
        Mencao(
            fonte_id=bites.id,
            mes=MES,
            sentimento="neg",
            tema_texto="Abastecimento",
            subtema="Água turva",
            uf="RJ",
            perfil_autor="Cidadão",
        )
    )
    sessao.flush()

    no_tema = _da_sociedade(sessao, tema="Abastecimento")
    dentro = obter_recorte(
        sessao=sessao, usuario=_QuemOlha(), codigo="sociedade", mes="2026-06", tema="Abastecimento"
    )

    assert no_tema.recorte_filtrado is True
    assert [bloco.recorta for bloco in dentro.dentro][0] == "subtema"
    #: E AS LINHAS SÃO AS DE DENTRO DO TEMA: os dois subtemas dele, não os do mês.
    do_subtema = dentro.dentro[0]
    assert {linha["rotulo"] for linha in do_subtema.dados} == {"Falta de água", "Água turva"}
    #: E O TEMA NÃO SE REPETE dentro de si mesmo.
    assert "tema" not in [bloco.recorta for bloco in dentro.dentro]


