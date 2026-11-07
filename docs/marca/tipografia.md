# Favo 3D — Tipografia da marca

> Implementação no projeto: fontes hospedadas localmente em `app/static/fonts/` (declaradas em
> `app/static/css/fonts.css`); tokens em `app/static/css/app.css` (`:root`). O sistema roda em rede
> interna, então não usamos o link do Google Fonts em produção (constitution.md §4).

## Famílias
| Papel | Fonte | Pesos | Fallback |
|---|---|---|---|
| Display / títulos | **Sora** | 600 (SemiBold), 800 (ExtraBold) | system-ui, sans-serif |
| Texto / interface | **Inter** | 400 (Regular), 500 (Medium), 600 (SemiBold) | system-ui, sans-serif |

Google Fonts (origem dos arquivos):
https://fonts.googleapis.com/css2?family=Sora:wght@600;800&family=Inter:wght@400;500;600&display=swap

## Escala (base 16px, razão 1.25)
| Token | Tamanho | Fonte / peso | Altura de linha | Espaçamento | Uso |
|---|---|---|---|---|---|
| display | 61px | Sora 800 | 1.0 | -0.04em | Hero, banners |
| h1 | 49px | Sora 800 | 1.05 | -0.03em | Título de página |
| h2 | 39px | Sora 800 | 1.1 | -0.02em | Seções |
| h3 | 31px | Sora 600 | 1.2 | -0.01em | Subseções, cards grandes |
| h4 | 25px | Sora 600 | 1.25 | 0 | Títulos de card |
| h5 | 20px | Sora 600 | 1.3 | 0 | Títulos pequenos |
| body-lg | 18px | Inter 400 | 1.6 | 0 | Texto de destaque |
| body | 16px | Inter 400 | 1.6 | 0 | Texto padrão |
| body-sm | 14px | Inter 400 | 1.5 | 0 | Texto secundário |
| label | 14px | Inter 600 | 1.2 | 0.01em | Botões, campos, menus |
| caption | 12px | Inter 500 | 1.4 | 0.02em | Legendas, metadados |
| overline | 12px | Inter 600 | 1.2 | 0.2em, CAIXA ALTA | Rótulos de seção |
| price | 25px | Sora 800 | 1.0 | -0.01em | Preços (números tabulares) |

## Cores de texto
| Token | Hex | Uso |
|---|---|---|
| text-primary | #2A2118 (Própolis) | Títulos e texto principal |
| text-secondary | #6B5E4F | Texto de apoio, legendas |
| text-accent | #B86E00 | Destaques em fundo claro (só ≥ 20px ou peso 600+) |
| text-on-dark | #FBF3E4 (Cera) | Texto sobre fundo escuro |
| accent-on-dark | #F2A71B (Mel) | Destaques sobre fundo escuro |

Fundo claro padrão: #FBF7EF. Nunca use #F2A71B como cor de texto em fundo claro (contraste insuficiente).

## Regras
- Títulos sempre em Sora; corpo, botões e formulários sempre em Inter.
- Máximo de 2 pesos por tela além do regular.
- Largura de parágrafo: 60–75 caracteres (max-width ≈ 680px).
- Números e preços: `font-variant-numeric: tabular-nums`.
- Caixa alta apenas no `overline`, nunca em títulos.
- Wordmark "favo3D" é logo, não texto: use o arquivo da marca, não recrie com a fonte.
  Arquivo em `app/static/brand/favo-logo.png` (original com a margem transparente recortada);
  `favicon-64.png` e `apple-touch-icon.png` são recortes do símbolo. Ainda não há versão para fundo escuro.
- Mobile (< 600px): display 39px, h1 31px, h2 25px, h3 20px; o restante se mantém.

## Tokens CSS
```css
:root {
  --font-display: 'Sora', system-ui, sans-serif;
  --font-body: 'Inter', system-ui, sans-serif;

  --fs-display: 3.8125rem; --fs-h1: 3.0625rem; --fs-h2: 2.4375rem;
  --fs-h3: 1.9375rem; --fs-h4: 1.5625rem; --fs-h5: 1.25rem;
  --fs-body-lg: 1.125rem; --fs-body: 1rem; --fs-body-sm: 0.875rem;
  --fs-label: 0.875rem; --fs-caption: 0.75rem;

  --fw-regular: 400; --fw-medium: 500; --fw-semibold: 600; --fw-extrabold: 800;

  --color-text: #2A2118; --color-text-2: #6B5E4F; --color-accent-text: #B86E00;
  --color-on-dark: #FBF3E4; --color-accent: #F2A71B; --color-bg: #FBF7EF;
}
@media (max-width: 600px) {
  :root { --fs-display: 2.4375rem; --fs-h1: 1.9375rem; --fs-h2: 1.5625rem; --fs-h3: 1.25rem; }
}
```
