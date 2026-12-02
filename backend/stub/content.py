"""Textos fixos do stub: documentos de exemplo e resumos em Markdown.

São os mesmos da simulação do front, para as telas mostrarem o mesmo conteúdo
com o stub e com `npm run dev:mock`.
"""

from dataclasses import dataclass

SCANNED_DOCUMENT_NAME = "oficio-digitalizado-scan.pdf"


@dataclass(frozen=True)
class SeedDocument:
    name: str
    title: str
    pages: list[list[str]]


SEED_DOCUMENTS: list[SeedDocument] = [
    SeedDocument(
        name="relatorio-anual-2025.pdf",
        title="Relatório Anual 2025",
        pages=[
            [
                "Este relatório apresenta os resultados da organização no ano de "
                "2025, com foco em crescimento, eficiência operacional e "
                "investimentos em tecnologia.",
                "A receita líquida cresceu 18% em relação a 2024, puxada pela "
                "expansão dos serviços digitais e pela entrada em duas novas "
                "regiões.",
                "Os custos operacionais subiram 9%, abaixo do crescimento da "
                "receita, o que elevou a margem operacional de 12% para 16%.",
            ],
            [
                "O programa de modernização migrou 70% dos sistemas internos para "
                "a nuvem, reduzindo o tempo médio de entrega de novas "
                "funcionalidades de 6 para 2 semanas.",
                "A satisfação dos clientes, medida por pesquisa trimestral, passou "
                "de 7,8 para 8,6 pontos.",
                "O quadro de colaboradores aumentou em 120 pessoas, com destaque "
                "para as áreas de dados e atendimento.",
            ],
            [
                "Para 2026, a diretoria recomenda concluir a migração para a "
                "nuvem, ampliar a automação do atendimento e manter o "
                "investimento em capacitação.",
                "Os principais riscos identificados são a dependência de "
                "fornecedores de infraestrutura e a concorrência crescente no "
                "mercado digital.",
            ],
        ],
    ),
    SeedDocument(
        name="contrato-de-servicos.pdf",
        title="Contrato de Prestação de Serviços",
        pages=[
            [
                "As partes celebram o presente contrato de prestação de serviços "
                "de desenvolvimento de software, com vigência de 12 meses a partir "
                "da assinatura.",
                "A contratada se obriga a entregar os módulos descritos no Anexo I, "
                "observando os prazos do cronograma e os padrões de qualidade "
                "acordados.",
                "O valor mensal é de R$ 18.000,00, reajustado anualmente pelo IPCA, "
                "com pagamento até o quinto dia útil de cada mês.",
            ],
            [
                "O atraso injustificado na entrega gera multa de 2% sobre o valor "
                "mensal por semana de atraso, limitada a 10%.",
                "As informações trocadas entre as partes são confidenciais e não "
                "podem ser divulgadas sem autorização por escrito.",
                "Qualquer das partes pode rescindir o contrato com aviso prévio de "
                "30 dias, sem multa, desde que quite as obrigações pendentes.",
            ],
        ],
    ),
    SeedDocument(
        name="artigo-computacao-em-nuvem.pdf",
        title="Computação em Nuvem na Administração Pública",
        pages=[
            [
                "Este artigo analisa a adoção de computação em nuvem por órgãos "
                "públicos brasileiros entre 2020 e 2025.",
                "A pesquisa ouviu 84 órgãos federais e estaduais e identificou que "
                "61% já usam algum serviço de nuvem pública.",
            ],
            [
                "Os principais motivos de adoção são a redução de custos com "
                "infraestrutura própria e a rapidez para disponibilizar novos "
                "serviços ao cidadão.",
                "As barreiras mais citadas são a insegurança jurídica nas "
                "contratações e a falta de profissionais capacitados.",
            ],
            [
                "Órgãos com equipe dedicada de governança em nuvem relataram "
                "economia média de 23% no primeiro ano.",
                "A segurança da informação aparece como preocupação central, mas a "
                "maioria dos órgãos avalia que os provedores oferecem controles "
                "superiores aos ambientes locais.",
            ],
            [
                "O artigo conclui que a adoção tende a crescer e recomenda modelos "
                "de contratação padronizados e programas de capacitação contínua.",
            ],
        ],
    ),
]


def single_summary_markdown(name: str, page_count: int) -> str:
    pagina = "página" if page_count == 1 else "páginas"
    return "\n".join(
        [
            "## Visão geral",
            f'O documento "{name}" tem {page_count} {pagina} e apresenta o tema '
            "central, o contexto e os objetivos do texto de forma organizada.",
            "",
            "## Pontos principais",
            "- Descreve o cenário atual e os números que sustentam a análise.",
            "- Destaca os resultados mais relevantes e as mudanças em relação ao "
            "período anterior.",
            "- Aponta os riscos e as limitações identificados pelos autores.",
            "- Lista as ações recomendadas e os responsáveis por cada uma.",
            "",
            "## Conclusões",
            "O texto conclui que os resultados são positivos, mas dependem da "
            "continuidade das ações recomendadas.",
        ]
    )


def consolidated_summary_markdown(names: list[str]) -> str:
    listed = ", ".join(f'"{name}"' for name in names)
    linhas = [
        "## Visão geral",
        f"Os documentos {listed} tratam de planejamento, resultados e "
        "compromissos assumidos, cada um sob um ponto de vista diferente.",
        "",
        "## Temas em comum",
        f"- Metas e prazos definidos ({', '.join(names)}).",
        f"- Preocupação com custos e eficiência ({', '.join(names[:2])}).",
        "",
        "## Diferenças e pontos específicos",
    ]
    linhas += [
        f"- {name}: traz detalhes próprios que não aparecem nos demais documentos."
        for name in names
    ]
    linhas += [
        "",
        "## Conclusão",
        "Em conjunto, os documentos mostram um cenário coerente, com objetivos "
        "alinhados e riscos que precisam de acompanhamento.",
    ]
    return "\n".join(linhas)
