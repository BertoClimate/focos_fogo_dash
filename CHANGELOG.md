# Alterações desta versão

Esta versão mantém o mesmo fluxo de atualização diária e o mesmo nome do script `focos_fogo_dash.py`, mas adapta o dashboard para a implantação prevista no site do CEMPA.

## Interface

- modo de incorporação automático quando aberto com `?embed=true`;
- remoção do grande cabeçalho interno quando incorporado;
- faixa compacta com data da base, período comparável e fonte;
- filtros de ano, bioma e município movidos para o topo;
- mapa municipal colocado em destaque na visão geral;
- ranking municipal ao lado do mapa em telas largas;
- layout amplo e responsivo para iframe;
- cabeçalho e logos preservados quando o dashboard é aberto diretamente, fora do iframe.

## Atualização do dashboard

- o cron continua fazendo o download e processamento uma vez por dia às 07:00;
- visitantes nunca acionam downloads;
- o banco SQLite continua sendo publicado de forma atômica;
- sessões abertas verificam a assinatura do snapshot a cada 10 minutos;
- se o snapshot não mudou, a página não é recarregada;
- quando um novo snapshot é detectado, o cache é limpo e a sessão relê a nova base.

## Publicação no CEMPA

- página institucional final: `https://cempa.ufg.br/p/focos-ativos-fogo-queimadas`;
- subdomínio recomendado para o serviço: `https://focos.cempa.ufg.br`;
- exemplo de `iframe` incluído em `deploy/iframe_cempa.html.example`;
- exemplo de Nginx atualizado para o subdomínio;
- exemplo de systemd atualizado para manter o Streamlit apenas em `127.0.0.1:8501`;
- configuração padrão do Streamlit alterada para escutar somente em localhost, adequada ao uso atrás de proxy reverso.
