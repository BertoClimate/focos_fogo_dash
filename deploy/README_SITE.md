# Implantação do focos_fogo_dash no CEMPA

Página institucional final:

```text
https://cempa.ufg.br/p/focos-ativos-fogo-queimadas
```

Endereço recomendado para o serviço Streamlit:

```text
https://focos.cempa.ufg.br
```

## Arquitetura

```text
INPE
  ↓
cron diário às 07:00
  ↓
focos_fogo_dash.py --update-only
  ↓
data/dashboard/focos_fogo_dash.sqlite
  ↓
Streamlit em 127.0.0.1:8501
  ↓
Nginx + HTTPS
  ↓
https://focos.cempa.ufg.br
  ↓
iframe
  ↓
https://cempa.ufg.br/p/focos-ativos-fogo-queimadas
```

## 1. Primeira atualização

```bash
python focos_fogo_dash.py --update-only --force
```

## 2. Instalar cron diário

```bash
bash deploy/install_daily_cron.sh
```

Confira:

```bash
crontab -l
```

Log:

```bash
tail -f data/cache/dashboard_update.log
```

## 3. Instalar como serviço

Edite `deploy/focos-fogo-dash.service.example` e substitua:

- `SEU_USUARIO`;
- `/CAMINHO/DO/PROJETO`;
- `/CAMINHO/DO/PYTHON`.

Depois:

```bash
sudo cp deploy/focos-fogo-dash.service.example /etc/systemd/system/focos-fogo-dash.service
sudo systemctl daemon-reload
sudo systemctl enable --now focos-fogo-dash
sudo systemctl status focos-fogo-dash
```

## 4. Nginx

Use `deploy/nginx_focos_location.conf.example` como modelo para o subdomínio `focos.cempa.ufg.br`.

Depois:

```bash
sudo nginx -t
sudo systemctl reload nginx
```

A equipe responsável pelo servidor deve configurar o HTTPS válido para o subdomínio.

## 5. Inserção na página do CEMPA

Use o conteúdo de:

```text
deploy/iframe_cempa.html.example
```

O endereço utilizado no iframe é:

```text
https://focos.cempa.ufg.br/?embed=true
```

No modo `embed=true`, o dashboard remove o cabeçalho redundante, usa filtros horizontais no topo e prioriza o mapa municipal.

## 6. Atualização sem reiniciar o Streamlit

O cron publica o SQLite de forma atômica. O Streamlit continua em execução. A cada 10 minutos cada sessão verifica a assinatura do snapshot; somente se o banco mudou os dados são recarregados.
