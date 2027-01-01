# Resumo em português

Este repositório distribui dicionários livres para uso sem internet e mostra **como eles
foram feitos**. O objetivo é que qualquer pessoa possa entender, conferir e repetir o processo.

## O dicionário polonês

Ele reúne o Wikcionário polonês, com definições em polonês, e a parte polonesa do Wikcionário
inglês, com definições em inglês. Os verbetes das duas edições não são misturados. O processo
tem quatro etapas:

1. **Extração:** o programa baixa os arquivos oficiais das duas edições, separa o polonês e
   compara as formas com o SGJP, o Dicionário Gramatical da Língua Polonesa.
2. **Complemento:** preenche casos que faltam, quando uma fonte confiável concorda com tudo o
   que o verbete já mostra.
3. **Flexão:** para o que ainda falta, aprende como se comportam palavras com o mesmo final.
   As formas geradas assim recebem um **asterisco**.
4. **Correção:** corrige erros conhecidos, listados um a um, e monta o arquivo final.

Na dúvida, o programa deixa a lacuna em vez de adivinhar.

## Como repetir

```bash
git clone https://github.com/estatisticomoura/LinguaWiki-dictionaries.git
cd LinguaWiki-dictionaries
python3 -m venv .venv && . .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 build.py pl
```

Leva alguns minutos. No final, o programa informa se o resultado é idêntico ao publicado. Esse
caminho parte de um pacote-base já extraído. O caminho completo, desde os arquivos do
Wikcionário, leva horas e está em [REPRODUCE.md](REPRODUCE.md), em inglês.

## O dicionário tcheco

Ele reúne o Wikcionário tcheco e a parte tcheca do Wikcionário em inglês, sem misturar as definições.
Não há aqui um dicionário de referência como o SGJP, então as formas foram só comparadas entre as duas
edições. Os erros claros, 475 formas, foram corrigidos depois de uma segunda conferência; 22 casos duvidosos ficaram como estão nas fontes. O processo, mais curto, está em
[languages/cs/README.md](../languages/cs/README.md).

## O dicionário de latim

Ele traz a parte latina do Wikcionário em inglês e o dicionário de Lewis e Short, de 1879, lado a lado e sem misturar os textos.
O LEMLAT, com autorização do autor, serviu só para conferir as formas: nada dele está no dicionário.
As declinações, os gêneros e parte das vogais longas foram comparados com dicionários impressos, o que levou a 238 correções. O processo está em
[languages/la/README.md](../languages/la/README.md).

## Outros idiomas

As quatro etapas foram organizadas para servir de modelo. Os programas têm nomes que dizem o
que fazem, e os que terminam em `_pl` contêm regras do polonês. O guia
[ADD-A-LANGUAGE.md](ADD-A-LANGUAGE.md), em inglês, explica o que se reaproveita, o que precisa
ser reescrito e o que aprendemos com o polonês.

## Qualidade

Escondendo tabelas completas e pedindo ao programa que as refizesse, 99,87% das formas
previstas para palavras simples fora do SGJP e 99,14% das previstas para expressões
coincidiram com o Wikcionário. Isso mede concordância, não verdade, e **nenhum falante nativo
revisou o resultado**. Os limites estão em [QUALITY.md](QUALITY.md).

Em cada dicionário novo, e sempre que um antigo é refeito com cópias mais recentes, o programa lista
os verbetes que podem ter sofrido vandalismo pouco antes da cópia: aqueles cuja última edição foi
desfeita depois, ou foi anônima e recente. Uma pessoa confere a lista.

## O que você pode fazer

- **Dicionários, dados e documentação:** licença CC BY-SA 4.0. Pode usar, alterar e até vender,
  desde que cite as fontes e mantenha a mesma licença.
- **Código:** licença MIT.
- **Dados do SGJP e do PoliMorf:** mantenha os avisos de [NOTICE.md](../NOTICE.md).

O projeto é de Caio Moura Quina. O código foi escrito com ajuda de ferramentas de inteligência
artificial, sob a direção do autor, que definiu as regras e testou os resultados.
