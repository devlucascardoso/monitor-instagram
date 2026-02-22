# Engenharia Reversa - AnonyIG

O site `anonyig.com` (alternativa funcional ao `storiesig.info`) utiliza uma estrutura que permite o download via proxy para evitar bloqueios do Instagram.

## Fluxo de Funcionamento:
1.  **Busca:** O usuário digita o username. O site faz uma requisição para carregar o perfil.
2.  **Abas:** Existem abas para `POSTS`, `STORIES`, `HIGHLIGHTS` e `REELS`.
3.  **Download:** Cada item tem um botão de download que aponta para uma URL do tipo:
    `https://media.anonyig.com/get?__sig=[SIG]&__expires=[EXP]&uri=[ENCODED_IG_URL]&filename=[FILENAME]`

## Desafios para Automação:
-   **JavaScript Rendering:** O conteúdo é carregado dinamicamente via JS.
-   **Assinatura (__sig):** Os links de download expiram e possuem uma assinatura gerada no lado do servidor ou via JS complexo.
-   **Bot Detection:** O site pode bloquear requisições automatizadas se não houver um cabeçalho de User-Agent adequado ou se o comportamento for muito robótico.

## Estratégia de Automação:
Usar um navegador headless (como Playwright ou Selenium) para simular o usuário, clicar nas abas desejadas e extrair os links de download diretamente do DOM. Isso evita a necessidade de decifrar a lógica da assinatura `__sig`.
