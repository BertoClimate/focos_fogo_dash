# focos_fogo_dash

Dashboard interativo para monitoramento diário de focos ativos de fogo e queimadas em Goiás, utilizando dados do Programa Queimadas/INPE.

O projeto foi preparado para funcionamento contínuo em ambiente institucional, com atualização automática dos dados e integração com a página do CEMPA:

**https://cempa.ufg.br/p/focos-ativos-fogo-queimadas**

---

## Objetivo

O `focos_fogo_dash` foi desenvolvido para:

- baixar automaticamente os dados mais recentes do Programa Queimadas/INPE;
- manter o histórico de focos desde 2020;
- comparar o ano corrente com os anos anteriores usando a mesma janela temporal;
- gerar indicadores estaduais e municipais;
- disponibilizar mapas, rankings e séries temporais interativas;
- atualizar os dados diariamente sem depender da ação dos usuários;
- permitir consulta simultânea por várias pessoas;
- funcionar integrado ao site institucional do CEMPA;
- evitar a geração de figuras PNG ou PDF.

As visualizações são produzidas diretamente no navegador por meio do Streamlit.

---

## Fonte dos dados

Os focos são obtidos do Programa Queimadas do Instituto Nacional de Pesquisas Espaciais — INPE.

Satélite de referência:

```text
AQUA_M-T
```

Estrutura padronizada dos registros:

```text
id_bdq
foco_id
lat
lon
data_pas
pais
estado
municipio
bioma
```

O processamento é filtrado para o estado de Goiás.

---

## Estrutura do projeto

```text
focos_fogo_dash/
├── focos_fogo_dash.py
├── README.md
├── requirements.txt
├── .gitignore
├── .streamlit/
│   └── config.toml
├── assets/
│   └── logos/
├── data/
│   ├── historico/
│   ├── cache/
│   └── dashboard/
└── deploy/
    ├── install_daily_cron.sh
    ├── focos-fogo-dash.service.example
    ├── nginx_focos_location.conf.example
    └── README_SITE.md
```

### `data/historico/`

Contém os arquivos históricos anuais.

Exemplo:

```text
focos_br_ref_2020.zip
focos_br_ref_2021.zip
focos_br_ref_2022.zip
focos_br_ref_2023.zip
focos_br_ref_2024.zip
focos_br_ref_2025.zip
```

Os arquivos também podem estar em formato CSV, desde que mantenham o padrão esperado pelo script.

### `data/cache/`

Armazena downloads, arquivos temporários e logs de atualização.

### `data/dashboard/`

Armazena o banco SQLite utilizado pelo dashboard:

```text
data/dashboard/focos_fogo_dash.sqlite
```

---

# Funcionamento geral

A atualização dos dados é separada da visualização.

```text
                  CRON
               diariamente
                  07:00
                    │
                    ▼
          Programa Queimadas / INPE
                    │
                    ▼
             download dos dados
                    │
                    ▼
          consolidação do ano atual
                    │
                    ▼
        histórico + ano corrente
                    │
                    ▼
        processamento dos indicadores
                    │
                    ▼
             banco SQLite novo
                    │
                    ▼
       data/dashboard/focos_fogo_dash.sqlite
                    │
                    ▼
              Dashboard Streamlit
                    │
          ┌─────────┴─────────┐
          ▼                   ▼
      usuário 1           usuário N
```

O visitante do site não inicia downloads.

O servidor atualiza os dados uma vez por dia e todos os usuários consultam o mesmo banco já processado.

---

## Janela temporal comparável

As comparações utilizam o mesmo período em todos os anos.

Se a atualização ocorrer em 17 de agosto de 2026:

```text
2020 → 01/01 a 17/08
2021 → 01/01 a 17/08
2022 → 01/01 a 17/08
2023 → 01/01 a 17/08
2024 → 01/01 a 17/08
2025 → 01/01 a 17/08
2026 → 01/01 a 17/08
```

Isso evita comparar um ano corrente incompleto com anos históricos completos.

---

# Instalação

Entre no diretório do projeto:

```bash
cd /caminho/focos_fogo_dash
```

Instale as dependências:

```bash
python -m pip install -r requirements.txt
```

---

## Primeira atualização

Antes de disponibilizar o dashboard, gere o primeiro banco atualizado:

```bash
python focos_fogo_dash.py --update-only --force
```

Esse comando:

1. baixa os dados mais recentes;
2. consolida o ano corrente;
3. carrega o histórico;
4. aplica a janela temporal comparável;
5. calcula os indicadores;
6. cria o banco SQLite consumido pelo dashboard.

O arquivo principal será:

```text
data/dashboard/focos_fogo_dash.sqlite
```

---

## Executar localmente

```bash
python -m streamlit run focos_fogo_dash.py
```

A aplicação ficará disponível normalmente em:

```text
http://localhost:8501
```

Durante desenvolvimento, também pode aparecer um endereço da rede local.

Para produção, não é recomendado expor diretamente a porta `8501` para a internet.

---

# Atualização automática diária

A atualização deve ser executada pelo servidor, independentemente de o dashboard estar sendo acessado.

Para instalar a rotina diária:

```bash
bash deploy/install_daily_cron.sh
```

Confira:

```bash
crontab -l
```

A configuração prevista é:

```cron
0 7 * * *
```

Portanto, o processo inicia diariamente às **07:00**.

O comando executado é equivalente a:

```bash
python focos_fogo_dash.py --update-only
```

---

## Sequência diária

```text
07:00
  │
  ▼
cron inicia
  │
  ▼
download do INPE
  │
  ▼
consolidação
  │
  ▼
processamento
  │
  ▼
novo SQLite
  │
  ▼
publicação do novo snapshot
  │
  ▼
dashboard passa a utilizar os dados atualizados
```

O tempo de processamento pode variar. Por isso, 07:00 é o horário de início da atualização, e não necessariamente o horário exato em que o novo banco estará pronto.

---

## Log da atualização

Para acompanhar:

```bash
tail -f data/cache/dashboard_update.log
```

Para consultar apenas as últimas linhas:

```bash
tail -n 100 data/cache/dashboard_update.log
```

---

## Proteção contra duas atualizações simultâneas

A rotina utiliza `flock`.

Exemplo:

```text
07:00 → primeira atualização inicia
07:01 → outra execução tenta iniciar
       → bloqueada
```

Isso evita corrupção de arquivos e processamento duplicado.

---

# Atualização segura do SQLite

O banco que está sendo utilizado pelos visitantes não é sobrescrito durante o processamento.

Primeiro é criado um arquivo temporário:

```text
focos_fogo_dash.sqlite.tmp
```

Somente depois de toda a atualização terminar com sucesso ocorre a troca:

```text
focos_fogo_dash.sqlite.tmp
             │
             ▼
focos_fogo_dash.sqlite
```

Se ocorrer uma falha:

```text
download/processamento falha
          │
          ▼
arquivo temporário não é publicado
          │
          ▼
último SQLite válido permanece disponível
          │
          ▼
dashboard continua funcionando
```

Esse comportamento é importante para uso institucional com vários usuários.

---

# Atualização das páginas que já estão abertas

O download dos dados ocorre apenas uma vez por dia pelo cron.

Separadamente, uma sessão do dashboard que já esteja aberta verifica periodicamente a assinatura do snapshot local. A página só é recarregada quando o cron realmente publicou um banco diferente.

Intervalo configurado:

```python
AUTO_REFRESH_SECONDS = 600
```

Isso corresponde a:

```text
10 minutos
```

Exemplo:

```text
07:00 → cron inicia

07:08 → novo SQLite fica pronto

07:13 → a sessão verifica a assinatura do SQLite

07:13 → detecta que o snapshot mudou e só então recarrega os dados
```

Um usuário que abrir o dashboard depois de 07:08 já utilizará o banco novo imediatamente.

Quando não houve mudança no snapshot, a verificação termina sem recarregar a página. Em nenhum caso essa verificação executa novo download do INPE.

---

# Integração com o site do CEMPA

A página pública será:

**https://cempa.ufg.br/p/focos-ativos-fogo-queimadas**

Essa página deve permanecer como uma página institucional normal do CEMPA.

Ela pode conter:

- título;
- texto explicativo;
- informações sobre a fonte dos dados;
- créditos;
- metodologia resumida;
- dashboard interativo incorporado.

O Streamlit fica responsável apenas pela parte interativa.

---

## Arquitetura recomendada para o site

A configuração recomendada é disponibilizar o dashboard em um endereço próprio:

```text
https://focos.cempa.ufg.br
```

e incorporá-lo na página:

```text
https://cempa.ufg.br/p/focos-ativos-fogo-queimadas
```

Arquitetura:

```text
                    INPE
                     │
                     ▼
               cron — 07:00
                     │
                     ▼
              focos_fogo_dash.py
                     │
                     ▼
                SQLite local
                     │
                     ▼
                 Streamlit
                     │
                     ▼
                   Nginx
                     │
                     ▼
        https://focos.cempa.ufg.br
                     │
                     ▼
                  iframe
                     │
                     ▼
https://cempa.ufg.br/p/focos-ativos-fogo-queimadas
```

---

## Por que utilizar `focos.cempa.ufg.br`

Separar o dashboard do CMS principal permite:

- atualizar o código do dashboard sem modificar a página institucional;
- reiniciar o Streamlit independentemente do site;
- manter o banco e os downloads em um servidor próprio;
- configurar logs separados;
- utilizar HTTPS;
- controlar a aplicação com `systemd`;
- utilizar Nginx como proxy reverso;
- facilitar manutenção futura.

Para o visitante, entretanto, a experiência continua ocorrendo dentro da página do CEMPA.

---

# Aparência esperada na página do CEMPA

O dashboard não deve repetir o cabeçalho institucional.

A página pode ficar aproximadamente assim:

```text
┌──────────────────────────────────────────────────────────────┐
│                         CEMPA                                │
│               cabeçalho e menu institucional                │
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  Focos Ativos de Fogo e Queimadas                           │
│                                                              │
│  Monitoramento dos focos de calor em Goiás com dados        │
│  do Programa Queimadas/INPE.                                │
│                                                              │
│  Fonte, metodologia e informações institucionais.           │
│                                                              │
│  ┌────────────────────────────────────────────────────────┐  │
│  │                                                        │  │
│  │               DASHBOARD INTERATIVO                    │  │
│  │                                                        │  │
│  │  Última atualização                                   │  │
│  │                                                        │  │
│  │  [Visão geral] [Municípios] [Mapa] [Biomas] [Dados]   │  │
│  │                                                        │  │
│  │  indicadores                                           │  │
│  │  mapa municipal interativo                             │  │
│  │  ranking                                               │  │
│  │  evolução temporal                                     │  │
│  │                                                        │  │
│  └────────────────────────────────────────────────────────┘  │
│                                                              │
├──────────────────────────────────────────────────────────────┤
│                    rodapé institucional                      │
└──────────────────────────────────────────────────────────────┘
```

A URL visível para o usuário continua sendo:

```text
https://cempa.ufg.br/p/focos-ativos-fogo-queimadas
```

### Comportamento quando incorporado

Quando o endereço é aberto com `?embed=true`, o dashboard entra automaticamente no modo de incorporação:

- não repete o grande título institucional dentro do Streamlit;
- mostra apenas uma faixa compacta com a data da base, período comparável e fonte;
- mantém os filtros na parte superior do painel;
- deixa o mapa em posição de destaque na visão geral;
- mantém as abas e controles interativos;
- utiliza o espaço horizontal disponível no iframe.

Ao abrir o dashboard diretamente, sem `?embed=true`, o cabeçalho próprio e as logos continuam disponíveis para uso independente.

---

# Layout recomendado do dashboard

Para integração ao site, o dashboard deve utilizar a largura disponível da página.

No topo da área interativa ficam a data da base e os filtros horizontais de ano, bioma e município. Logo abaixo aparecem as abas:

```text
Última atualização: DD/MM/AAAA HH:MM

Ano [▼]   Bioma [▼]   Município [▼]   [Recarregar]

[ Visão geral ] [ Municípios ] [ Mapa ] [ Biomas ] [ Dados ]
```

Abaixo ficam os indicadores e, imediatamente depois, o mapa como elemento principal da visão geral:

```text
┌───────────────┐ ┌───────────────┐ ┌───────────────┐ ┌───────────────┐
│ Focos atuais  │ │ Média hist.   │ │ Variação (%)  │ │ Mun. ativos   │
└───────────────┘ └───────────────┘ └───────────────┘ └───────────────┘

┌──────────────────────────────────┐ ┌────────────────────────┐
│                                  │ │                        │
│          MAPA DE GOIÁS           │ │ RANKING DE MUNICÍPIOS │
│                                  │ │                        │
└──────────────────────────────────┘ └────────────────────────┘
```

E, na sequência:

```text
┌────────────────────────────────────────────────────────────┐
│                  EVOLUÇÃO TEMPORAL                         │
└────────────────────────────────────────────────────────────┘
```

O mapa deve ser um dos elementos centrais da página.

---

# Visualização municipal

Ao selecionar um município, o dashboard deve permitir consultar:

- total de focos no ano corrente;
- média histórica;
- diferença absoluta;
- variação percentual;
- posição no ranking estadual;
- evolução anual;
- evolução mensal;
- evolução semanal;
- localização dos focos;
- distribuição por bioma;
- dados individuais disponíveis.

A escolha do município deve ocorrer dentro do próprio dashboard sem abrir outra página.

---

# Visualização em celular

O layout deve ser responsivo.

### Desktop

```text
[indicador] [indicador] [indicador]

[        mapa        ] [       ranking       ]

[                série temporal              ]
```

### Celular

```text
[indicador]

[indicador]

[indicador]

[mapa]

[ranking]

[série temporal]
```

Isso permite que a mesma página seja utilizada em computadores, tablets e smartphones.

---

# Incorporação na página

Caso o dashboard seja publicado em:

```text
https://focos.cempa.ufg.br
```

a página do CEMPA pode incorporá-lo com:

```html
<iframe
    src="https://focos.cempa.ufg.br/?embed=true"
    width="100%"
    height="1450"
    style="
        border: 0;
        width: 100%;
        min-height: 1450px;
        background: white;
    "
    loading="lazy">
</iframe>
```

O parâmetro:

```text
?embed=true
```

é utilizado para deixar a apresentação do Streamlit mais adequada à incorporação.

A altura pode ser ajustada conforme o conteúdo final.

---

# Streamlit em produção

Durante desenvolvimento:

```text
http://localhost:8501
```

Em produção, o Streamlit deve ficar acessível apenas internamente:

```text
127.0.0.1:8501
```

O acesso externo deve ser feito pelo Nginx:

```text
https://focos.cempa.ufg.br
```

Portanto:

```text
Internet
   │
   ▼
HTTPS / porta 443
   │
   ▼
Nginx
   │
   ▼
127.0.0.1:8501
   │
   ▼
Streamlit
```

Não é necessário abrir publicamente a porta `8501`.

---

# Nginx

O repositório inclui:

```text
deploy/nginx_focos_location.conf.example
```

O Nginx será responsável por receber:

```text
https://focos.cempa.ufg.br
```

e encaminhar para:

```text
http://127.0.0.1:8501
```

Depois de alterar a configuração:

```bash
sudo nginx -t
```

Se estiver correta:

```bash
sudo systemctl reload nginx
```

---

# HTTPS

O endereço público deve utilizar:

```text
https://focos.cempa.ufg.br
```

O certificado deve ser configurado na infraestrutura institucional ou no Nginx.

O Streamlit pode continuar utilizando HTTP internamente:

```text
http://127.0.0.1:8501
```

---

# Execução permanente com systemd

O Streamlit não deve depender de um terminal aberto.

O repositório inclui:

```text
deploy/focos-fogo-dash.service.example
```

Depois de configurado:

```bash
sudo systemctl start focos-fogo-dash
sudo systemctl status focos-fogo-dash
```

Para iniciar automaticamente junto com o servidor:

```bash
sudo systemctl enable focos-fogo-dash
```

Reiniciar:

```bash
sudo systemctl restart focos-fogo-dash
```

Parar:

```bash
sudo systemctl stop focos-fogo-dash
```

---

# Comportamento durante a atualização diária

O dashboard continua disponível enquanto o cron trabalha.

Exemplo:

```text
06:55 → usuários acessando normalmente

07:00 → cron inicia o download

07:04 → download concluído

07:07 → processamento em andamento

07:09 → novo SQLite criado

07:09 → snapshot novo publicado

07:09+ → novas sessões utilizam o banco atualizado

até 10 minutos depois → páginas que já estavam abertas recarregam
```

Não é necessário reiniciar o Streamlit após cada atualização diária.

---

# Caso o INPE esteja indisponível

Se a atualização falhar:

```text
INPE indisponível
       │
       ▼
download falha
       │
       ▼
novo SQLite não é publicado
       │
       ▼
último banco válido permanece
       │
       ▼
site continua funcionando
```

O erro poderá ser consultado em:

```text
data/cache/dashboard_update.log
```

---

# Monitoramento do servidor

### Cron

```bash
crontab -l
```

### Log diário

```bash
tail -f data/cache/dashboard_update.log
```

### Streamlit

```bash
sudo systemctl status focos-fogo-dash
```

### Nginx

```bash
sudo nginx -t
sudo systemctl status nginx
```

### Reiniciar Streamlit

```bash
sudo systemctl restart focos-fogo-dash
```

---

# Fluxo operacional final

```text
                         INPE
                          │
                          ▼
                  cron diário — 07:00
                          │
                          ▼
                  focos_fogo_dash.py
                          │
                          ▼
                 processamento local
                          │
                          ▼
              focos_fogo_dash.sqlite
                          │
                          ▼
               Streamlit via systemd
                          │
                          ▼
                       Nginx
                          │
                          ▼
             https://focos.cempa.ufg.br
                          │
                          ▼
                       iframe
                          │
                          ▼
https://cempa.ufg.br/p/focos-ativos-fogo-queimadas
```

---

# Resumo da implantação

A solução foi estruturada para separar claramente três funções.

### Atualização

```text
cron
+
INPE
+
processamento
+
SQLite
```

### Aplicação

```text
Streamlit
+
systemd
```

### Publicação

```text
Nginx
+
HTTPS
+
focos.cempa.ufg.br
+
iframe no site do CEMPA
```

Página pública:

**https://cempa.ufg.br/p/focos-ativos-fogo-queimadas**

Endereço recomendado para o serviço:

```text
https://focos.cempa.ufg.br
```

A página institucional fica responsável pelo contexto, título, identidade visual e informações do CEMPA.

O `focos_fogo_dash` fica responsável pelos dados atualizados, filtros, mapas, séries temporais, rankings e demais elementos interativos.
