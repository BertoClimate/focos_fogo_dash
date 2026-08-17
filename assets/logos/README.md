# Logos das figuras

Coloque nesta pasta exatamente dois arquivos:

```text
logo_1.png
logo_2.png
```

As duas imagens são inseridas automaticamente no canto superior direito de **todas** as figuras estaduais e municipais.

Recomendações:

- formato PNG;
- fundo transparente;
- boa resolução;
- proporção horizontal;
- evitar margens vazias excessivas ao redor da marca.

Os arquivos também podem ser informados por linha de comando:

```bash
python focos_go_unificado.py \
  --logo-1 /caminho/primeira_logo.png \
  --logo-2 /caminho/segunda_logo.png
```

Quando uma logo não é encontrada, o programa registra um aviso e continua sem interromper a análise.
