--: A CLIPEI SOBE DIRETO, SEM PASSAR POR SCRIPT LOCAL PRA RENOMEAR COLUNA.
--:
--: O QUE ESTAVA ACONTECENDO. `mapeamento_colunas.colunas.tier` das três
--: fontes da Clipei (clipei, clipei_investidores, clipei_institucional) pedia
--: a coluna "Aegea Tier" — mas o export BRUTO que a Clipei manda vem com a
--: coluna "Tier", sem o prefixo. Quem subia o arquivo bruto direto recebia
--: "A planilha não tem as colunas que o cadastro desta fonte espera: Aegea
--: Tier, Atributo", e precisava rodar um script local (`preparar_clipei_para_
--: upload.py`) só pra renomear o cabeçalho antes de subir — achado 02/12/2026,
--: pedido do Jones pra tirar essa etapa manual.
--:
--: O ATRIBUTO (N1) NÃO PRECISA DO MESMO AJUSTE. Já é resolvido pelo cadastro
--: sozinho na subida (`ingerir_mencoes.regravar` chama `arvore_de_temas.
--: resolver`, que consulta `tema_apelido` — ver `0121`): ~80% das linhas (as
--: de confiança alta/média) já viram N1/N2/N3 sem o fornecedor mandar nem
--: ninguém preencher nada à mão. O resto (combinação nova ou de confiança
--: baixa) fica sem classificação até entrar numa migration de apelido própria,
--: com ou sem script — não é isto que bloqueava o upload.
--:
--: POR QUE TROCAR O NOME ESPERADO, E NÃO O EXPORT. O cadastro da fonte é
--: código nosso; o export é o fornecedor. Pedir pro fornecedor renomear uma
--: coluna é pedido que leva semanas e pode não vingar; ajustar o que ESTE
--: lado espera é mudança de um arquivo, hoje.
--:
--: AS TRÊS FONTES, E NÃO SÓ "clipei": `clipei_investidores` (0067) e
--: `clipei_institucional` (0111) nascem com uma CÓPIA do mapeamento da
--: `clipei`, tirada uma vez no `insert` delas — a partir daqui as três guardam
--: o próprio JSON, e mudar só a `clipei` deixaria as outras duas ainda pedindo
--: "Aegea Tier".
--:
--: Idempotente.

begin;

update score_fonte
   set mapeamento_colunas = jsonb_set(
         mapeamento_colunas,
         '{colunas,tier}',
         '"Tier"'::jsonb
       )
 where codigo in ('clipei', 'clipei_investidores', 'clipei_institucional')
   and mapeamento_colunas -> 'colunas' ->> 'tier' = 'Aegea Tier';

do $$
declare
    restantes integer;
begin
    select count(*)
      into restantes
      from score_fonte
     where codigo in ('clipei', 'clipei_investidores', 'clipei_institucional')
       and mapeamento_colunas -> 'colunas' ->> 'tier' is distinct from 'Tier';

    if restantes > 0 then
        raise exception
            'a troca de Aegea Tier -> Tier não fechou: % fontes da Clipei ainda não apontam para "Tier"',
            restantes;
    end if;
end $$;

commit;
