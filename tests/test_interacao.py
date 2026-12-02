"""As invariantes do agregado. Nenhum caminho grava um registro inválido."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest

from app.dominio.erros import RegraViolada
from app.dominio.frentes import (
    Frente,
    Imprensa,
    Institucional,
    Interna,
    Legislativo,
)
from app.dominio.identidade import Escopo, Papel, Perfil, UsuarioAtual
from app.dominio.interacao import (
    PAPEL_EQUIPE,
    PAPEL_PORTA_VOZ,
    Interacao,
    ParticipacaoAegea,
)
from app.dominio.politica import pode_editar


def nova(**ajustes) -> Interacao:
    padroes = dict(
        frente=Frente.IMPRENSA,
        data_interacao=date(2026, 5, 7),
        instituicao_id=uuid4(),
        uf="SP",
        status="confirmada",
        pauta="Reajuste tarifário em concessões",
    )
    return Interacao(**{**padroes, **ajustes})


# -- invariantes -------------------------------------------------------------


def test_a_agenda_vale_sem_pauta():
    """A AGENDA VALE SEM PAUTA.

    Criar a agenda exige o que a IDENTIFICA, e o assunto em palavras nao e
    isso: `temas` diz o assunto de forma classificada — que e o que o painel
    consegue somar — e `expectativa` diz o que se quer dele.

    O teste continua existindo para que a mudanca seja deliberada: voltar a
    exigir pauta quebra esta linha, e quem quebrar vai ler o porque.
    """
    assert nova(pauta=None).pauta is None
    assert nova(pauta="   ").pauta == "   "


def test_uf_e_obrigatoria_e_validada():
    with pytest.raises(RegraViolada, match="Abrangência inválida"):
        nova(uf="ZZ")


def test_data_da_interacao_no_futuro_distante_e_recusada():
    """Achado em produção (02/12/2026): um dígito a mais no ano (2926 em vez
    de 2026) virava o registro mais "recente" do banco e o Painel tentava
    desenhar ~10.800 meses vazios até ele — gráfico em branco pro CRM
    inteiro, por um erro de digitação. A regra barra na entrada."""
    with pytest.raises(RegraViolada, match="muito no futuro"):
        nova(data_interacao=date(2926, 11, 25))


def test_data_da_interacao_no_passado_distante_e_recusada():
    with pytest.raises(RegraViolada, match="muito antiga"):
        nova(data_interacao=date(1926, 11, 25))


def test_mensagem_da_data_invalida_e_em_dd_mm_aaaa():
    with pytest.raises(RegraViolada, match=r"25/11/2926") as excinfo:
        nova(data_interacao=date(2926, 11, 25))
    assert "2926-11-25" not in str(excinfo.value)


def test_data_da_interacao_dentro_da_janela_e_aceita():
    """A janela é larga de propósito — carga histórica real e agenda
    planejada de verdade não podem esbarrar nela."""
    assert nova(data_interacao=date(2015, 1, 1)).data_interacao == date(2015, 1, 1)
    assert nova(data_interacao=date(2028, 1, 1)).data_interacao == date(2028, 1, 1)


def test_areas_aceita_varias_e_comeca_vazia():
    """Mesmo padrão de `temas`: tupla de ids, vazia por padrão, várias por
    interação — ver `0029_area_interna.sql`."""
    assert nova().areas == ()
    assert nova(areas=(1, 2)).areas == (1, 2)


def test_uf_aceita_nacional_e_internacional():
    assert nova(uf="NA").uf == "NA"
    assert nova(uf="IN").uf == "IN"


def test_formato_interacao_id_e_opcional_e_editavel():
    """Ortogonal a `frente` — ver `0038_formato_interacao.sql`. Nasce sem
    valor, e uma agenda continua valendo sem ele."""
    interacao = nova()
    assert interacao.formato_interacao_id is None

    interacao.alterar(formato_interacao_id=3)
    assert interacao.formato_interacao_id == 3


def test_tier_nao_positivo_e_recusado():
    """O domínio só barra o que é absurdo em qualquer configuração.

    QUAIS níveis existem é decisão do banco: são linhas em `relevancia`, e
    `interacao.tier` tem chave estrangeira para lá. Uma lista escrita aqui
    seria mais uma cópia — com a do `Recorte`, a do `check` no schema e as
    opções do filtro no front — e nada obrigaria as quatro a concordar.

    Um nível INEXISTENTE é recusado pelo banco, e isso está coberto em
    `tests/test_dicionarios_sao_a_fonte.py`.
    """
    with pytest.raises(RegraViolada, match="Tier inválido"):
        nova(tier=0)
    with pytest.raises(RegraViolada, match="Tier inválido"):
        nova(tier=-1)


def test_tier_alem_dos_tres_primeiros_e_aceito_pelo_dominio():
    """Tier 4 existe no banco, e o domínio não pode ser quem o recusa."""
    assert nova(tier=4).tier == 4


def test_extensao_precisa_corresponder_a_frente():
    with pytest.raises(RegraViolada, match="espera dados de"):
        nova(frente=Frente.GOVERNO, extensao=Imprensa(formato="entrevista_online"))


def test_governo_parceiros_e_eventos_compartilham_a_mesma_extensao():
    for frente in (Frente.GOVERNO, Frente.PARCEIROS, Frente.EVENTOS):
        interacao = nova(frente=frente, extensao=Institucional(natureza_orgao="executivo"))
        assert isinstance(interacao.extensao, Institucional)


def test_data_de_publicacao_anterior_ao_atendimento_e_recusada():
    with pytest.raises(RegraViolada, match="anterior à data"):
        Imprensa(data_atendida=date(2026, 5, 10), data_publicacao=date(2026, 5, 1))


def test_prioridade_legislativa_invalida_e_recusada():
    with pytest.raises(RegraViolada, match="Prioridade inválida"):
        Legislativo(prioridade="urgentissima")


def test_complexidade_interna_invalida_e_recusada():
    with pytest.raises(RegraViolada, match="Complexidade inválido"):
        Interna(complexidade="altissima")


def test_prazo_negativo_e_recusado():
    with pytest.raises(RegraViolada, match="não pode ser negativo"):
        Interna(prazo_dias=-3)


# -- porta-vozes -------------------------------------------------------------


def test_uma_interacao_pode_ter_varios_porta_vozes():
    radames, andre = uuid4(), uuid4()
    interacao = nova(
        participacoes=(
            ParticipacaoAegea(radames, PAPEL_PORTA_VOZ),
            ParticipacaoAegea(andre, PAPEL_PORTA_VOZ),
        )
    )
    assert interacao.porta_vozes == (radames, andre)


def test_equipe_nao_entra_na_lista_de_porta_vozes():
    porta_voz, apoio = uuid4(), uuid4()
    interacao = nova(
        participacoes=(
            ParticipacaoAegea(porta_voz, PAPEL_PORTA_VOZ),
            ParticipacaoAegea(apoio, PAPEL_EQUIPE),
        )
    )
    assert interacao.porta_vozes == (porta_voz,)


def test_mesma_pessoa_duas_vezes_no_mesmo_papel_e_recusada():
    pessoa = uuid4()
    with pytest.raises(RegraViolada, match="duas vezes no mesmo papel"):
        nova(
            participacoes=(
                ParticipacaoAegea(pessoa, PAPEL_PORTA_VOZ),
                ParticipacaoAegea(pessoa, PAPEL_PORTA_VOZ),
            )
        )


def test_mesma_pessoa_em_papeis_diferentes_e_permitida():
    pessoa = uuid4()
    interacao = nova(
        participacoes=(
            ParticipacaoAegea(pessoa, PAPEL_PORTA_VOZ),
            ParticipacaoAegea(pessoa, PAPEL_EQUIPE),
        )
    )
    assert len(interacao.participacoes) == 2


def test_papel_desconhecido_e_recusado():
    with pytest.raises(RegraViolada, match="Papel inválido"):
        ParticipacaoAegea(uuid4(), "assessor")


# -- edição ------------------------------------------------------------------


def test_alterar_revalida_o_agregado():
    interacao = nova()
    with pytest.raises(RegraViolada, match="Abrangência inválida"):
        interacao.alterar(uf="ZZ")


def test_alterar_campo_inexistente_e_recusado():
    interacao = nova()
    with pytest.raises(RegraViolada, match="não editável"):
        interacao.alterar(inventado="x")


def test_campos_de_auditoria_nao_sao_editaveis():
    interacao = nova()
    with pytest.raises(RegraViolada, match="não editável"):
        interacao.alterar(criado_por=uuid4())


def test_trocar_de_frente_exige_extensao_compativel():
    interacao = nova(extensao=Imprensa(formato="entrevista_online"))
    with pytest.raises(RegraViolada, match="espera dados de"):
        interacao.alterar(frente=Frente.LEGISLATIVO)


def test_dias_parada_alimenta_a_fila_de_pendencias():
    interacao = nova(data_interacao=date(2026, 6, 1))
    assert interacao.dias_parada(hoje=date(2026, 8, 24)) == 84


# -- permissões --------------------------------------------------------------


#: Espelham as linhas semeadas pela migration 0003. Ficam aqui, e nao numa
#: fixture de banco, porque estes testes sao de dominio puro: a politica so
#: precisa das bandeiras, nao de onde elas foram lidas.
PAPEIS = {
    Perfil.CRM_EDICAO: Papel(
        codigo="crm_edicao", nome="Analista",
        pode_criar=True, pode_editar_proprio=True,
        ve_campos_sensiveis=True, ve_diretorio=True, pode_exportar=True,
    ),
    Perfil.PLATAFORMA_EDICAO: Papel(
        codigo="plataforma_edicao", nome="Coordenacao",
        pode_criar=True, pode_editar_proprio=True, pode_editar_tudo=True,
        administra_dicionarios=True, administra_acessos=True,
        ve_campos_sensiveis=True, ve_diretorio=True, pode_exportar=True,
    ),
    Perfil.INTELIGENCIA_DE_MERCADO_LEITURA: Papel(
        codigo="inteligencia_de_mercado_leitura", nome="Diretoria",
        ve_campos_sensiveis=True, ve_diretorio=True, pode_exportar=True,
    ),
    Perfil.SCORE_LEITURA: Papel(codigo="score_leitura", nome="Externo"),
}


def usuario(perfil: Perfil, id_=None, escopo: Escopo | None = None) -> UsuarioAtual:
    return UsuarioAtual(
        id=id_ or uuid4(),
        nome="Fulano",
        email="f@aegea.com.br",
        papel=PAPEIS[perfil],
        escopo=escopo or Escopo.total(),
    )


def test_analista_edita_o_que_criou():
    autor = usuario(Perfil.CRM_EDICAO)
    interacao = nova(criado_por=autor.id)
    assert pode_editar(autor, interacao)


def test_analista_nao_edita_registro_alheio():
    autor = usuario(Perfil.CRM_EDICAO)
    outro = usuario(Perfil.CRM_EDICAO)
    interacao = nova(criado_por=autor.id)
    assert not pode_editar(outro, interacao)


def test_coordenacao_edita_tudo():
    interacao = nova(criado_por=uuid4())
    assert pode_editar(usuario(Perfil.PLATAFORMA_EDICAO), interacao)


def test_diretoria_nao_edita_nada():
    diretoria = usuario(Perfil.INTELIGENCIA_DE_MERCADO_LEITURA)
    interacao = nova(criado_por=diretoria.id)
    assert not pode_editar(diretoria, interacao)
    assert diretoria.somente_leitura
