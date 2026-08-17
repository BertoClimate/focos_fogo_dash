# Dados históricos

Coloque nesta pasta os arquivos anuais históricos no padrão:

```text
focos_br_ref_2020.csv ou focos_br_ref_2020.zip
focos_br_ref_2021.csv ou focos_br_ref_2021.zip
focos_br_ref_2022.csv ou focos_br_ref_2022.zip
focos_br_ref_2023.csv ou focos_br_ref_2023.zip
focos_br_ref_2024.csv ou focos_br_ref_2024.zip
focos_br_ref_2025.csv ou focos_br_ref_2025.zip
```

O CSV interno deve conter:

```text
id_bdq,foco_id,lat,lon,data_pas,pais,estado,municipio,bioma
```

O ano corrente não precisa ser colocado aqui: o próprio `focos_go_dashboard_unico_v2.py` baixa e atualiza os dados do INPE.

> Para publicar no Streamlit Community Cloud, os históricos precisam estar disponíveis no repositório (ou o código precisa ser adaptado para outra fonte persistente). Este `.gitignore` permite versionar os arquivos de `data/historico/`.
