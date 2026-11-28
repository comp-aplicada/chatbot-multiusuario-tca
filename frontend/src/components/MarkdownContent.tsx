import Markdown, { type Components } from 'react-markdown'

const markdownComponents: Components = {
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noreferrer">
      {children}
    </a>
  ),
}

export function MarkdownContent({ content }: { content: string }) {
  return (
    <div className="markdown">
      <Markdown components={markdownComponents}>{content}</Markdown>
    </div>
  )
}
