export interface SeedDocument {
  name: string
  title: string
  pages: string[][]
}

export const SEED_DOCUMENTS: SeedDocument[] = [
  {
    name: 'relatorio-anual-2025.pdf',
    title: 'Relatório Anual 2025',
    pages: [
      [
        'Este relatório apresenta os resultados da organização no ano de 2025, com foco em crescimento, eficiência operacional e investimentos em tecnologia.',
        'A receita líquida cresceu 18% em relação a 2024, puxada pela expansão dos serviços digitais e pela entrada em duas novas regiões.',
        'Os custos operacionais subiram 9%, abaixo do crescimento da receita, o que elevou a margem operacional de 12% para 16%.',
      ],
      [
        'O programa de modernização migrou 70% dos sistemas internos para a nuvem, reduzindo o tempo médio de entrega de novas funcionalidades de 6 para 2 semanas.',
        'A satisfação dos clientes, medida por pesquisa trimestral, passou de 7,8 para 8,6 pontos.',
        'O quadro de colaboradores aumentou em 120 pessoas, com destaque para as áreas de dados e atendimento.',
      ],
      [
        'Para 2026, a diretoria recomenda concluir a migração para a nuvem, ampliar a automação do atendimento e manter o investimento em capacitação.',
        'Os principais riscos identificados são a dependência de fornecedores de infraestrutura e a concorrência crescente no mercado digital.',
      ],
    ],
  },
  {
    name: 'contrato-de-servicos.pdf',
    title: 'Contrato de Prestação de Serviços',
    pages: [
      [
        'As partes celebram o presente contrato de prestação de serviços de desenvolvimento de software, com vigência de 12 meses a partir da assinatura.',
        'A contratada se obriga a entregar os módulos descritos no Anexo I, observando os prazos do cronograma e os padrões de qualidade acordados.',
        'O valor mensal é de R$ 18.000,00, reajustado anualmente pelo IPCA, com pagamento até o quinto dia útil de cada mês.',
      ],
      [
        'O atraso injustificado na entrega gera multa de 2% sobre o valor mensal por semana de atraso, limitada a 10%.',
        'As informações trocadas entre as partes são confidenciais e não podem ser divulgadas sem autorização por escrito.',
        'Qualquer das partes pode rescindir o contrato com aviso prévio de 30 dias, sem multa, desde que quite as obrigações pendentes.',
      ],
    ],
  },
  {
    name: 'artigo-computacao-em-nuvem.pdf',
    title: 'Computação em Nuvem na Administração Pública',
    pages: [
      [
        'Este artigo analisa a adoção de computação em nuvem por órgãos públicos brasileiros entre 2020 e 2025.',
        'A pesquisa ouviu 84 órgãos federais e estaduais e identificou que 61% já usam algum serviço de nuvem pública.',
      ],
      [
        'Os principais motivos de adoção são a redução de custos com infraestrutura própria e a rapidez para disponibilizar novos serviços ao cidadão.',
        'As barreiras mais citadas são a insegurança jurídica nas contratações e a falta de profissionais capacitados.',
      ],
      [
        'Órgãos com equipe dedicada de governança em nuvem relataram economia média de 23% no primeiro ano.',
        'A segurança da informação aparece como preocupação central, mas a maioria dos órgãos avalia que os provedores oferecem controles superiores aos ambientes locais.',
      ],
      [
        'O artigo conclui que a adoção tende a crescer e recomenda modelos de contratação padronizados e programas de capacitação contínua.',
      ],
    ],
  },
]

export const SCANNED_DOCUMENT_NAME = 'oficio-digitalizado-scan.pdf'

export function singleSummaryMarkdown(name: string, pageCount: number): string {
  return [
    '## Visão geral',
    `O documento "${name}" tem ${pageCount} ${pageCount === 1 ? 'página' : 'páginas'} e apresenta o tema central, o contexto e os objetivos do texto de forma organizada.`,
    '',
    '## Pontos principais',
    '- Descreve o cenário atual e os números que sustentam a análise.',
    '- Destaca os resultados mais relevantes e as mudanças em relação ao período anterior.',
    '- Aponta os riscos e as limitações identificados pelos autores.',
    '- Lista as ações recomendadas e os responsáveis por cada uma.',
    '',
    '## Conclusões',
    'O texto conclui que os resultados são positivos, mas dependem da continuidade das ações recomendadas.',
  ].join('\n')
}

export function consolidatedSummaryMarkdown(names: string[]): string {
  const listed = names.map((name) => `"${name}"`).join(', ')
  return [
    '## Visão geral',
    `Os documentos ${listed} tratam de planejamento, resultados e compromissos assumidos, cada um sob um ponto de vista diferente.`,
    '',
    '## Temas em comum',
    `- Metas e prazos definidos (${names.join(', ')}).`,
    `- Preocupação com custos e eficiência (${names.slice(0, 2).join(', ')}).`,
    '',
    '## Diferenças e pontos específicos',
    ...names.map((name) => `- ${name}: traz detalhes próprios que não aparecem nos demais documentos.`),
    '',
    '## Conclusão',
    'Em conjunto, os documentos mostram um cenário coerente, com objetivos alinhados e riscos que precisam de acompanhamento.',
  ].join('\n')
}
