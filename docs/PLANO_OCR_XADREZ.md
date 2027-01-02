# Plano: leitura de xadrez no Ratica com os motores do ChessVisionOFF, do AbbyChessCraft e do ruru-chess

Versão 6, 2026-12-31, depois de cinco rodadas de crítica. Base: `93fd6ef` (`fork/xadrez`). Só plano: nada em `src/` foi mudado.

## 1. Resposta curta

- **O maior ganho não depende de motor novo.** Dez livros de figurina da biblioteca já trazem uma camada de texto de terceiros, e o Ratica a usa sem reler a página. Em 3 páginas de cada, essa camada tem 20 lances com peça bem formados; as mesmas páginas, relidas pelo próprio Ratica, têm 2.086.
- **ChessVisionOFF**: a rede de glifos dele já é a do Ratica (mesmo arquivo). Falta aproveitar o que há em volta dela: tratar cada tipo de livro de um jeito, o árbitro e a guarda de leitura.
- **AbbyChessCraft**: o leitor de linha PP-OCRv6 small ajuda nos scans ruins, só nas linhas duvidosas. Poucos livros da biblioteca parecem precisar dele, então fica atrás de um portão. A rede de glifos dele já foi medida no Ratica e reprovada.
- **ruru-chess**: duas ideias a testar, a votação por forma no livro inteiro e a votação pela legalidade. O classificador de figurinas dele não superou o atual nos mesmos recortes.
- **Símbolos de avaliação** (± ∓ ⩲ ∞ …): na página nítida o Ratica acerta 95,9%; na degradada, só 61,3%. Quem os lê bem é a própria rede do ChessVisionOFF; uma regra que confia mais nela depois do lance chegou a 79,9% sem sinal errado novo (P3). O PP-OCRv6 não serve para isso.
- **O P7 conserta 3 desses 10 livros; os outros 7, com três quartos dos lances, são ClearScan e dependem do P8.**
- **Os pesos da rede de glifos ficam para uso pessoal** (decisão do dono em 01/01/2027, P6): não são distribuídos, e a origem do treino não está registrada. Quem não tem o arquivo lê os scans só com o Tesseract, sem figurinas.
- **Dois defeitos a corrigir já**: em livro russo, o Ratica troca `Ф98—с7` por `♔98—с7` e `ферзевом` por `♔ерзевом`; e uma releitura do livro descarta correções feitas à mão.

## 2. O que foi medido

Termos usados no plano:

- **Lance bem formado**: tem a forma de um lance (`♘f3`, `exd5`, `O-O`); não quer dizer que seja o lance impresso.
- **`SURE` e `WORD_SURE`** (`glyph_ocr.py`): a certeza que a rede de glifos precisa ter para pôr uma figurina (0,98) e para reler uma palavra inteira (0,9).
- **Palavra conhecida**: em minúsculas, de 4 letras ou mais, vista em pelo menos duas páginas do livro.
- **Marcas** são `!`, `?` e combinações; **avaliações** são ± ∓ ⩲ ⩱ ∞ `+-` `-+` → ↑ ∆ e semelhantes. "Sinais" são as duas juntas.

Os scripts estão em `bench/ocr_medicoes/`.

### 2.1 Páginas de livro digital desenhadas como scan

Doze livros de `bench/sinais.py`, 4 páginas cada (48), a 300 dpi: as 4 com **mais sinais** entre as páginas 61 e 110, portanto páginas densas de variantes, não páginas típicas. "Degradada" é a mesma página a 180 dpi, borrada, com menos contraste e ruído, redesenhada a 300 dpi. A referência é o texto do PDF digital. Letra de peça e figurina contam como iguais. "A mais" são itens lidos que a página não tem; uma troca conta como uma perda e um "a mais". "Nº errado" é número + lado + lance que a página não tem.

Página **degradada**:

| Leitura | Lances (2.845) | A mais | Nº + lance (1.791) | Nº errado | Sinais (665) | Sinais a mais |
|---|---|---|---|---|---|---|
| Tesseract sozinho | 24,89% | 353 | – | – | 76,24% | 8 |
| **Ratica hoje** | **81,30%** | 106 | 77,95% | 43 | 86,02% | 7 |
| P2: `SURE` 0,5 com lance inteiro | 83,48% | 99 | 80,29% | 42 | 86,02% | 7 |
| PP-OCRv6 com figurinas da rede atual, sempre | 89,95% | 179 | – | – | 88,12% | 42 |
| **P12: escolha por linha, sobre o P2** | **89,17%** | **91** | **88,05%** | **39** | **89,62%** | 9 |

Página **nítida**:

| Leitura | Lances (2.845) | A mais | Nº + lance (1.791) | Nº errado | Sinais (665) | Sinais a mais |
|---|---|---|---|---|---|---|
| Ratica hoje | 99,26% | 20 | 99,50% | 5 | 98,65% | 0 |
| PP-OCRv6 com figurinas da rede atual, sempre | 94,97% | 105 | – | – | 88,27% | 42 |
| Escolha por linha, sobre hoje | 99,33% | 20 | 99,66% | 4 | 98,95% | 0 |

Sinais separados, itens certos e a mais:

| Leitura | Avaliações (194) | A mais | Marcas (471) | A mais |
|---|---|---|---|---|
| Nítida, hoje | 95,9% | 0 | 99,8% | 0 |
| **Degradada, hoje e com P2** | **61,3%** | 1 | 96,2% | 6 |
| Degradada, P2 e escolha por linha | 70,1% | 2 | 97,7% | 7 |
| **Degradada, P2 e P3** | **79,9%** | 1 | – | – |
| Degradada, P2, P3 e escolha por linha | 85,6% | 1 | – | – |

- Na degradada perdem-se hoje 75 avaliações: ± 21, ⩲ 14, ∓ 9, ∞ 8, ⯹ 7, `+-` 4, ⩱ 4 e outras 8. A rede lê a maioria (`♗e6F` é ∓ com 0,82), mas `WORD_SURE` 0,9 a barra. A regra do P3 também nasceu destas 48 páginas; em 10 páginas de livros reais não trocou nada, nem para bem nem para mal.
- **P2 sobre hoje**, degradada: +2,2 pontos.
- **P12 sobre o P2**, degradada: +5,7 pontos, IC95 por livro de +4,4 a +7,2; os 12 livros melhoram. Na nítida, sobre hoje: +0,1 (de −0,07 a +0,20), sem diferença demonstrada.
- A regra do P12 foi escrita olhando estas mesmas 48 páginas. Escolher a variante em 11 livros e medir no 12º não derruba o ganho, mas todas as variantes nasceram destas páginas.
- Os números juntam o texto das palavras; ainda não passaram pela escrita no PDF nem por `extract` (P11).
- Linhas duvidosas na leitura de hoje: 57 de 1.376 na nítida e 294 de 1.373 na degradada. O PP-OCRv6 só precisa ler essas.
- `WORD_SURE` 0,7 em vez de 0,9: na nítida perde 3 lances e 12 sinais; na degradada, sobre `SURE` 0,5, ganha 45 lances. Fica em 0,9, porque os livros reais se parecem mais com a página nítida (2.3).
- Prosa: PP-OCRv6 e Tesseract empatam (97,8% e 98,0% das palavras na nítida; 97,7% e 97,9% na degradada).
- Tempo por página, máquina ocupada, todas as linhas lidas: Tesseract 2,1 a 2,9 s, rede de glifos 1,8 a 2,9 s, PP-OCRv6 3,7 a 4,1 s.

### 2.2 Livros reais com camada de terceiros

Dos 62 PDFs de `ChessVisionOFF_Puro/PDF`, 29 são reconhecidos como scan: 14 sem texto, que o Ratica lê, e 15 com camada, que ele não relê. Outros foram feitos no ClearScan do Acrobat, que troca a imagem das letras por fontes, e passam por digitais. Três páginas sorteadas por livro (semente 7), lances com peça ou longos, inteiros e bem formados, Tesseract na língua do livro:

| Livros de figurina | Camada | Relido | | Livros de letras | Camada | Relido |
|---|---|---|---|---|---|---|
| Aagaard, *A Matter of Endgame Technique* | 0 | 151 | | Brinckmann (alemão) | 122 | 96 |
| Yusupov 4 (espanhol) | 3 | 326 | | Gunderam (alemão) | 184 | 156 |
| *Vishy Anand* | 0 | 70 | | Gutmayer (alemão) | 29 | 24 |
| Nunn, *Minor Piece Endings* (ClearScan) | 2 | 201 | | Kasparian (inglês) | 155 | 134 |
| Nunn, *Pawnless Endings* (ClearScan) | 0 | 215 | | Kmoch (holandês) | 99 | 99 |
| *Practical Chess Defence* (ClearScan) | 0 | 110 | | Mieses (holandês) | 99 | 88 |
| Burgess (ClearScan) | 0 | 132 | | *Kemeri 1937* (alemão, notação longa) | 111 | 97 |
| Karpov, *Combinations 1* (ClearScan) | 0 | 594 | | Euwe e Kramer 1-2 (alemão, ClearScan) | 111 | 114 |
| *Secrets of Chess Training* (ClearScan) | 15 | 155 | | Schiller (inglês, ClearScan) | 81 | 43 |
| Yusupov, *Build Up* (ClearScan) | 0 | 132 | | Neumann 1870 (francês) | 71 | 56 |
| **Soma** | **20** | **2.086** | | **Soma** | **1.062** | **907** |

- **Livro de figurina: reler. Livro de letras: manter a camada.**
- A tabela conta forma, não acerto. Uma conferência visual de 5 páginas, feita por um dos críticos, não achou peça trocada por outra; achou peças perdidas e `:` de captura perdido (`♕:h7` → `♕h7`, 4 de 34 lances numa página de *Vishy*).
- Prosa: as palavras que a releitura do Aagaard "perde" são coordenadas de diagrama (`abcdefgh`) e lixo (`iiifslllfsi`). Contar palavras não serve de guarda; é preciso contar palavras conhecidas.

### 2.3 Com que página os scans reais se parecem

Fração dos tokens com casa que não formam lance, na leitura de hoje. Nas páginas simuladas: **2,2%** na nítida e **13,8%** na degradada. Nos livros reais de figurina em inglês ou espanhol:

| Faixa | Livros |
|---|---|
| 0% a 6% | Aagaard (dois), Nunn (dois), Karpov (dois), Burgess, *Practical Chess Defence*, *Build Up*, *Vishy*, Yusupov 4 |
| 10% | *Secrets of Chess Training*, Gallagher |
| 16% | Flores Rios, Silman (só 32 tokens) |
| 46% | Vladimirov (110 dpi; livro de problemas, com notação própria) |

- **Onze de dezesseis se parecem com a página nítida**, onde o leitor de linha não mostrou ganho. É um indicador indireto: lance errado e bem formado não aparece nele.

### 2.4 Fatos que limitam os motores

- O alfabeto do PP-OCRv6 small (18.707 caracteres) cobre português, alemão, francês, espanhol (menos `¡`), polonês, tcheco, húngaro, romeno, turco e grego. **Não tem cirílico**, nem ⩲ ⩱ ⟳ ⨀ ⌓. Tem as classes ♔♕♖♗♘, mas não escreveu nenhuma em 109.416 caracteres.
- Em *Minor Piece Endings*, 24 formas de fonte ClearScan somam 975 leituras de figurina, e a rede lê sempre a mesma peça em cada forma. Isso mostra constância, não acerto. Em Burgess, Karpov e *Practical Chess Defence* as figurinas quase não estão na fonte.
- `onnxruntime` (MIT): a versão 1.32.0 exige macOS 14 em Apple Silicon; a 1.23.2 tem pacotes para macOS 13 (Apple Silicon e Intel), Windows e Linux, de 13 a 19 MB. O Ratica declara macOS 12, mas o PySide6 do `uv.lock` já exige macOS 13 e glibc 2.34.
- **Sem a rede de glifos, reler não resolve**: em 4 páginas de Nunn e Burgess, só o Tesseract dá 14 e 35 lances com peça, contra 204 e 316 com a rede.

### 2.5 O que falta para afirmar precisão

- **Não existe gabarito de scan real.** Os PGN dos livros só têm posições de diagrama, também lidas por OCR. O sorteio do ChessVisionOFF (`assets/texto_prosa/scan_ouro.json`) não foi transcrito.
- A degradação é inventada. Os 12 livros já ajustaram o Ratica e só têm figurina: 2.037 contra 42 lances com letra.
- O texto do PDF digital tem defeitos: o *Stonewall* escreve parte dos bispos como "B" e parte como ♗.

## 3. Contrato

| Item | Valor |
|---|---|
| Objetivo | Mais lances e sinais certos nos livros escaneados |
| Para quem | O leitor da tradução; quem decide é o dono do projeto |
| Erro inaceitável | Lance ou avaliação errados, bem formados, sem aviso (∓ no lugar de ± inverte o juízo) |
| Erro aceitável | Lance visivelmente ilegível, ou dúvida marcada à toa |
| Não pode piorar | Prosa, livros de letras, livros já bem lidos, PDF digital |
| Regra | Nenhum passo escreve o que nenhum leitor viu; número, legalidade e contexto só escolhem entre leituras |
| Reserva | Sem modelo, sem `onnxruntime` ou com erro, a leitura é a de antes do passo |
| Privacidade | Tudo na máquina; texto e recorte de livro não entram no git |

**Famílias de notação** (a régua e os portões são por família): figurina; letras latinas (KQRBN, KDTLS, RDTAC, RDTFC…); longa (`Sg8—f6`, `g1-f3`); descritiva (`P-K4`, `P4R`); cirílica; partida em colunas.

**Como ler os portões.** A unidade é o livro. "Não piora" quer dizer: nenhum livro perde mais que 1 lance ou 1 sinal, e a soma não cai. Onde o portão pede uma taxa de acerto, cada livro precisa de ao menos 150 lances transcritos fora das folhas fechadas; livro com menos recebe mais folhas. "Zero erro" em *n* casos só garante menos de 3/*n* de erro (95%).

## 4. Ordem

**Situação em 31/12/2026** (ramo `ocr-etapa-1`): P1a, P2, P3, P4 e P5 implementados; P7 implementado e desligado por
padrão (só relê quando o leitor pede); P1b com as 24 páginas sorteadas em `bench/data/local/ocr/`, à espera da
transcrição; P6 à espera da decisão sobre os pesos.

Medido pela régua (`bench/ocr.py`, 12 livros de figurina, antes → depois, páginas densas / por sorteio):

| | lances | sinais de avaliação |
|---|---|---|
| nítidas | 99,40% → 99,40% / 99,50% → 99,56% | 95,88% → 96,39% / 94,20% → 95,65% |
| degradadas | 81,13% → 83,33% / 85,94% → 87,05% | 61,34% → 79,90% / 63,77% → 79,71% |

Nenhum livro perdeu lance nem sinal. Nas degradadas os lances a mais caem de 172 para 163. Três contadores sobem ou
descem um: um sinal a mais nas densas (o `±` novo está certo; deixou de esconder um errado antigo) e um lance numerado
errado a mais nas do sorteio, com um a menos nas densas. Figurinas em 100 páginas de 10 livros de letras: 0 (antes, 111).

**Situação em 01/01/2027** (ramo `ocr-roque-clearscan`): P9 implementado e medido: nos 12 livros, nenhuma diferença nas
quatro condições (nítidas e degradadas, densas e por sorteio). P8 implementado, só age quando o leitor pede a releitura
(`src/ratica/retyped.py`). A página fica como está: os lances, números e sinais vêm da releitura, a prosa é a do PDF, e o
negrito sai da espessura de cada palavra, não da fonte, porque uma mesma fonte `Fd…` mistura pesos.

Lances inteiros na camada → depois do P8, em 4 páginas de cada livro (isto mede transporte e forma, não acerto):

| Livro | antes | depois | na releitura |
|---|---|---|---|
| Burgess | 0 | 362 | 364 |
| Karpov 1 (*World Champions*) | 3 | 803 | 804 |
| *Minor Piece Endings* | 3 | 391 | 391 |
| *Pawnless Endings* | 0 | 270 | 270 |
| *Practical Chess Defence* | 1 | 196 | 198 |
| *Secrets of Chess Training* | 1 | 130 | 129 |
| *Build Up* | 1 | 173 | 172 |

Portão do P8, ponto a ponto:
- **95% dos lances no gabarito: não medido.** Falta o gabarito (P1b); por isso o passo fica desligado por padrão.
- Prosa: nas mesmas páginas, só saem palavras que eram lance mal lido.
- Letra antiga sob a nova: nenhuma, em uma página de Burgess, Karpov 1 e *Minor Piece* traduzida e vista a olho.
- Corpo: sem redução nesses livros. Número de blocos: muda (*Minor Piece* 112 → 96, *Build Up* 104 → 118), porque lances
  que passavam por fórmula voltam a ser parágrafo. O portão pedia número igual.
- Negrito: 92,9% de acordo com os colchetes de Karpov 1; em *Practical Chess Defence* quase não é achado, porque os dois
  pesos saem quase iguais na impressão. As 10 páginas foram
  vistas a olho em 01/01/2027 e **não passaram**: lances sozinhos na linha saíam finos, porque a perna do "g" e a
  figurina faziam a linha curta passar por letra maior. Corrigido (o tamanho vem agora do PDF); resta negrito a mais em
  algumas variantes de *Pawnless* e *Minor Piece*, e *Practical* continua sem solução.
- Releitura: casas repetidas (`♕d8 d8`) e meia figurina (`♔H g7`, `♕% d5†`) corrigidas. Restam lances trocados mas bem
  formados (`5.♗c4` lido `5.♗e4`), que só o gabarito conta.
- Euwe: texto idêntico. Schiller: a releitura não é oferecida, e o livro fica como está.
- Resto conhecido: onde a releitura também erra, fica o texto antigo (`22 •• ..:.Xc4!`), e sobra algum ruído (`-H—`).

**Gabarito, 01/01/2027** (ramo `ocr-gabarito`): com as páginas transcritas, medida a leitura das 16 abertas; as 8 fechadas
seguem para o teste final. As páginas são redesenhadas como scan e relidas. Três mudanças: depois da coluna de uma casa,
"l" é 1 e "S" é 5 (`♖xcl`, `♗bS+`); a figurina já vista e os dois-pontos que fecham a palavra podem ser lidos com menos
certeza; e a peça da captura que ficou numa palavra à parte (`4 :b6`) volta ao lance.

| Livro | lances antes | depois | |
|---|---|---|---|
| Aagaard | 71/72 | 72/72 | 100% |
| Yusupov 4 | 230/235 | 233/235 | 99,1% |
| *Secrets* | 172/175 | 172/175 | 98,3% |
| Burgess | 259/285 | 279/285 | 97,9% |
| Karpov 1 | 625/642 | 628/642 | 97,8% |
| Flores Rios | 151/159 | 153/159 | 96,2% |
| Gallagher | 98/119 | 113/119 | 95,0% |
| *Vishy* | 60/67 | 62/67 | 92,5% |
| **Soma** | **1666/1754 (95,0%)** | **1712/1754 (97,6%)** | a mais: 29 → 24 |

- As regras foram feitas olhando estas páginas: o número que vale para livro novo é o das fechadas.
- P7: falta *Vishy* para os 95% pedidos (67 lances em 2 páginas; o plano já previa folhas a mais). Segue desligado por padrão.
- G3: três livros seguem abaixo de 97%, então a primeira condição vale; a do P12, medida abaixo, não.
- Resta: a dama de Gallagher lida como rei, e as setas e ∆ de Karpov 1.

**Portão G3, 01/01/2027: não passou.** A etapa 3 (P10 a P13) não começa. Regra do P12 com as mudanças pedidas no passo,
rodada fora do aplicativo nas mesmas 16 páginas (`bench/ocr_medicoes/g3.py`):

| Livro abaixo de 97% | perdidos hoje | recuperados | o PP-OCRv6 leu |
|---|---|---|---|
| Flores Rios | 6 | 1 | 3 |
| Gallagher | 6 | 2 | 2 |
| *Vishy* | 5 | 1 | 4 |
| **Soma** | **17** | **4 (24%; o portão pede um terço, 6)** | 9 |

- Nos 8 livros: 5 dos 42 perdidos voltam (1712 → 1717 de 1754); a mais, 24 → 22; números errados, 11 → 11.
- Em Flores Rios e *Vishy*, os 5 que o PP-OCRv6 leu e a regra deixou estão em linhas que ela não acha duvidosas: o lance
  errado é bem formado (`♖ce8` por `♖c8`) ou já não parece lance (`£5` por `f5`).
- A amostra é pequena: faltaram 2 lances para o portão. Um detector de dúvida mais largo só se reabre com páginas novas,
  porque seria ajustado olhando estas.

Um PR por linha. "Precisa de" é a dependência real; o que não depende pode andar junto.

| Passo | O que entrega | Precisa de |
|---|---|---|
| **Etapa 1: aproveitar o que já existe** | | |
| P1a | Régua | – |
| P1b | Gabarito de scans | horas do dono |
| P2 | Figurina só onde o livro tem figurina (conserta o russo) | P1a |
| P3 | **Sinais de avaliação depois do lance** | P1a |
| P4 | Correção e tradução salvas sobrevivem a uma releitura | – |
| P5 | Leitura que se pode parar e retomar | – |
| P6 | Rede de glifos ao alcance do usuário | decidido: uso pessoal |
| P7 | **Reler scans de figurina com camada ruim** | P1b, P2, P4, P5 |
| **Etapa 2: ClearScan** | | |
| P8 | **Corrigir livros ClearScan** | P7 |
| P9 | Roque com travessão | P1a |
| **Etapa 3: leitor de linha, só se passar no portão G3** | | |
| P10 | Pacote do leitor de linha | G3 |
| P11 | Escrever uma linha com outro número de palavras | G3 |
| P12 | **Escolha por linha** | P2, P3, P9, P10, P11 |
| P13 | Leituras divergentes como sugestão na janela | P12 |
| **Fecho de cada etapa** | | |
| P14 | Documentação, créditos e teste final | etapa pronta |

**Portão G3.** No gabarito de scans, a etapa 3 começa se ao menos 3 livros tiverem menos de 97% dos lances certos depois da etapa 1, e se a regra do P12, rodada fora do aplicativo, recuperar ao menos um terço dessas perdas sem aumentar os números errados. Senão, para aqui e registra o motivo.

**Se o gabarito não for feito**: P1a, P2 (menos o portão de scans), P3, P4, P5 e P9 seguem. P7 e P8 saem desligados por padrão, e a etapa 3 não começa.

**Onde isto sai.** Ramo novo a partir de `fork/xadrez`, PR para `xadrez` no fork (`DarcioAlberico/ratica`). O `main` do fork está atrás (PR 118). `titulos-por-contexto` muda `extract.py`: juntá-lo antes do P8. Este plano entra no primeiro PR. `origin` é o projeto original (`kaanncavdar/ratica`), e dele são hoje a identidade do aplicativo e o endereço de "relatar um problema". Antes de publicar instalador pelo fork: definir versão, identificador, pasta de dados e esse endereço. Contribuir com o original é decisão à parte, só com o que tiver licença resolvida. Na máquina do dono, o P7 funciona sem o P6, porque a rede já está instalada; sem o P6, o botão "Baixar e reler" vira "Como instalar".

**Em todo PR**: textos novos em inglês e em `pt.json` (`test_i18n.py` exige os dois).

Passos que mudam a leitura sobem `textocr.VERSION`; juntar numa versão publicada só os que ficarem prontos juntos.

## 5. Passos

### P1. Régua (P1a) e gabarito de scans (P1b)
- **Contexto**: `bench/sinais.py` só conta sinais em livros de figurina. Nada mede acerto em scan real.
- **Arquivos**: `bench/ocr.py`, `tests/test_bench_ocr.py`; dados em `bench/data/local/`, fora do git.
- **Fazer, régua (P1a)**:
  1. Partir de `bench/ocr_medicoes/` (o LEIAME diz o que é cada script): receita da degradação, regras de contagem e "bem formado". Contar lances, número + lado + lance, avaliações, marcas, palavras conhecidas e itens a mais; IC95 reamostrando livros; soma e média por livro.
  2. Medir sempre em `extract(cópia)`, o que o usuário recebe.
  3. Aceitar letras de peça da língua do livro, notação longa, descritiva e cirílica, captura com `x` e com `:`, roque com `-`, `–` e `—`.
  4. Entrar com as 48 páginas simuladas e mais 4 páginas sorteadas ao acaso de cada um dos 12 livros.
- **Fazer, gabarito (P1b)**:
  1. Transcrever só lances, números e sinais, na ordem da página, em 24 páginas: 3 sorteadas de cada um de 8 livros de figurina (Aagaard, Yusupov 4, *Vishy*, Gallagher, Flores Rios, *Secrets*, Karpov 1, Burgess).
  2. Transcrever olhando a imagem, sem ver a leitura do Ratica; segunda digitação em 6 das 24.
  3. **Precisa do dono.** O ChessVisionOFF estima 20 a 30 minutos por folha com texto inteiro; nessa base, 24 folhas e 6 repetidas dariam até 15 horas. Medir o tempo em 2 folhas antes de pedir o resto. *Vishy* tem poucos lances por página e vai precisar de folhas a mais.
- **Teste final congelado**: *100 Finais*, *300 Most Important Chess Positions*, *Construa Seu Xadrez 1*, *Converting an Extra Pawn*, *No estudies aperturas*, *The London Files* e *The Najdorf Bg5 Revisited 1*, sorteados de `PDF Digitais` (semente 20261231) entre os não citados no repositório; e 1 das 3 folhas de cada livro do gabarito, fechada até o P14.
- **Pronto quando**: o método antigo repete a tabela 2.1; a linha de base nova, em `extract`, está publicada ao lado; e a régua acusa `Ф98—с7` → `♔98—с7` (Болеславский, índice 60 no PDF).

### P2. Figurina só onde o livro tem figurina
- **Contexto**: `_figurines_seen` (`glyph_ocr.py`) põe figurina em qualquer palavra que não comece por minúscula. Só `SURE` 0,98 segura, e em russo nem ele.
- **Arquivos**: `glyph_ocr.py`, `textocr.py`, `tests/test_glyph_ocr.py`, `tests/test_textocr.py`.
- **Fazer**:
  1. Língua `rus`, `ukr` ou `bul`: nenhuma figurina no texto final, venha de `_figurines_seen`, `_read_anew`, `_put_signs` ou `_joined_moves`. Pode sair sozinha. Não desligar a rede: na mesma página ela conserta `92—44` → `d2-d4`. As casas e os sinais continuam a ser relidos; a letra da peça fica a do Tesseract ou passa à cirílica igual (`C` → `С`), porque `notation.PIECE_LETTERS` não conhece a latina em russo.
  2. A amostra de páginas lida para achar a língua passa a guardar o hOCR e devolver `(língua, família)`; com a língua dada, a amostra é lida nela. **Critério da família**: figurinas vistas com p ≥ 0,98 divididas pelas palavras com casa, com ao menos 30 dessas palavras. A partir de 0,3 é figurina; até 0,02 é letras; no meio, ou com amostra menor, indefinida. Em 10 páginas de figurina a menor razão foi 0,53; em três livros alemães foi 0. Os cortes são provisórios: conferir nos livros da tabela 2.2. A família vai como parâmetro de `fix_figurines` e fica gravada junto da cópia.
  3. Livro de letras ou descritivo: nenhuma figurina. Descritiva quase não tem casas: reconhecê-la por `P-K4`, `KtxP` e parecidos. Família indefinida: como hoje.
  4. Livro de figurina: `SURE` 0,98 → 0,5, mas leitura abaixo de 0,98 só vale se a palavra final for um lance inteiro. A checagem é uma função nova, ancorada nas duas pontas, aplicada depois de `_read_anew` e `_joined_moves`: `notation.is_notation_only` aceita `♖2f1%` e `♔e4♔`.
  5. Livro alemão: `_read_anew` rebaixa o cavalo (`2.Sf3` → `2.sf3`, 10 das 17 palavras mudadas numa página de Estrin). Manter a caixa do `S` lida pelo Tesseract.
- **Portão**: zero figurina em 100 páginas de 10 livros de letras, descritivos e cirílicos (não precisa de gabarito: ali toda figurina é erro); não piora os 12 livros nítidos; na degradada, piso do IC95 acima de 0 e "nº errado" não sobe.
- **Teste que muda**: `test_a_word_read_unsurely_is_left_as_tesseract_read_it` usa probabilidade 0,5 exata.
- **Reversão**: família "indefinida" e `SURE` 0,98.

### P3. Sinais de avaliação depois do lance
- **Contexto**: seção 2.1, sinais separados. `_read_anew` só aceita a palavra inteira com certeza 0,9, então um sinal lido com 0,85 se perde ou vira letra (`12.e30]` é `12.e3∞]`).
- **Arquivos**: `glyph_ocr.py`, `tests/test_glyph_ocr.py`. Não precisa de motor novo.
- **Fazer**: olhar só o que vem depois da última casa da palavra. Se o resto não for `!`, `?`, `+`, `#` ou fechamento, trocar esse pedaço pelo sinal que a rede vê ali com p ≥ 0,8. O lance não é tocado. A regra medida está em `bench/ocr_medicoes/sinais_cauda.py`.
- **Fora da regra**: ⯹ (a rede o lê como `;`), ∆ solto entre palavras e pares como `⩲/±`.
- **Portão**: avaliações na degradada em 75% ou mais; avaliações a mais, lances e página nítida não pioram; repetir nas páginas novas do P1a, que a regra não viu. O ganho em scan real sai do gabarito.
- **Reversão**: um limiar.

### P4. Correção e tradução salvas sobrevivem a uma releitura
- **Contexto**: hoje, se o texto de um bloco muda na releitura, `queue.py` (`load`) descarta a correção feita à mão, e o livro pronto volta a "não terminado". Foi reproduzido: um bloco corrigido `12.2f1` → `12.♗f1` volta a pendente. Subir `VERSION` já causa isso. Nada liga hoje o trabalho (`<saída>/<nome>.<língua>.ratica/job.sqlite`, em qualquer pasta) à cópia lida.
- **Arquivos**: `textocr.py`, `queue.py`, `service.py`, `corrections.py`, testes.
- **Fazer**:
  1. Gravar a chave da cópia na tabela `job`. Manter em `ocr/` um índice: PDF, chaves das cópias e pastas de trabalho que as usam.
  2. Livro com trabalho salvo continua na cópia com que foi feito, até o usuário pedir para reler. Quem chama `readable` passa a chave do trabalho.
  3. Acrescentar a página à tabela `blocks` e, antes de `load` apagar um bloco corrigido, guardar o texto, a correção e a página em tabela própria.
  4. Depois de reler, a correção guardada vira sugestão, casada por página e texto parecido; não se aplica sozinha.
  5. Apagar cópia antiga só quando nenhum trabalho do índice a usa.
- **Portão**: teste "corrigido na versão 8, aberto na 9" mantém a correção e o livro pronto; trabalho criado antes desta mudança, sem chave, abre sem perder nada.
- **Reversão**: as tabelas novas podem ficar; o código antigo as ignora.

### P5. Leitura que se pode parar e retomar
- **Contexto**: `_read_pages` desenha todas as páginas antes de recolher a primeira; parar ou falhar numa página perde tudo; a janela não mostra o botão Pausar durante a leitura. *A Matter of Endgame Technique* tem 898 páginas: a estimativa é de mais de uma hora de leitura.
- **Arquivos**: `textocr.py`, `service.py`, `gui.py`, testes.
- **Fazer**: guardar o resultado por página em `ocr/<chave>/` e retomar dali; desenhar em janela deslizante de `2 × workers`; mostrar Pausar; em erro de uma página, seguir e gravar `falharam: [páginas]`. `pending` conta essas páginas e a janela oferece tentar de novo; hoje, com a cópia pronta, ela nunca mais seria lida. Guardar também a língua escolhida, para a retomada não mudar de língua.
- **Limites para PDF estranho**: teto de pixels por página, com dpi menor quando passar (hoje uma página de 14.400 pontos pediria 3,6 GB); `timeout` por página no Tesseract.
- **Disco**: `ocr/` guarda cópias inteiras dos livros e não aparece na tela de espaço; mostrar e deixar apagar.
- **Portão**: interromper na página 50 e reabrir lê só as que faltam; cada página sai com o mesmo texto e as mesmas caixas da leitura contínua.

### P6. Rede de glifos ao alcance do usuário
**Decidido pelo dono em 01/01/2027: opção 3, uso pessoal.** Os pesos não são publicados nem treinados de novo; o README diz
que o arquivo não é distribuído, e a janela mostra "Como instalar" a quem não o tem. O resto deste passo não é feito.

- **Contexto**: P2, P7, P8 e P12 dependem de `char_classifier.pt` e `char_meta.json`. O README manda copiá-los do ChessVisionOFF, mas o `.gitignore` de lá os exclui e não há release: hoje só o dono os tem.
- **Decisão do dono, antes de tudo**: `char_meta.json` registra 607.713 amostras de treino de procedência "desconhecida", sem dizer de que livros vieram. Opções:
  1. publicar os pesos, com a origem descrita e a licença escolhida;
  2. treinar de novo com fontes de licença aberta, como faz `tools/train-figurines` do ruru-chess, e medir na régua do P1 antes de trocar;
  3. manter uso pessoal, e o README diz que a releitura exige um arquivo que não é distribuído.
- **Se for 1 ou 2, fazer**: release com commit e SHA-256 fixos; baixar por `install.download`; botão na tela de preparação; estado em `ratica fonts`; entrar na conta de espaço e na remoção.
- **Arquivos**: `install.py`, `service.py`, `gui.py`, `cli.py`, README, testes.
- **Portão**: numa pasta de dados vazia, um clique instala a rede e a leitura de uma página sintética traz figurinas.

### P7. Reler scans de figurina com camada ruim
- **Contexto**: seção 2.2.
- **Arquivos**: `textocr.py`, `scanned.py`, `cli.py`, `gui.py`, `service.py`, testes.
- **Fazer**:
  1. Candidato: scan cuja camada tem menos de 8 lances com peça por página em 3 páginas da amostra (nos livros de figurina o máximo foi 5; nos de letras o mínimo foi perto de 10). O corte só evita trabalho; quem decide é a prova: reler essas 3 páginas. Reler o livro só se a família for figurina e a releitura tiver ao menos 5 vezes mais lances bem formados **e** ao menos 5 por página. Sem o piso, 14 lances só do Tesseract passariam contra 0 da camada. Na tabela 2.2, a menor razão entre os livros de figurina é 10, e a maior entre os de letras é 1,03.
  2. Decidir **por página** (sem texto, scan com camada, ClearScan, digital): *Build Up* mistura os tipos. Gravar em `ocr/<chave>/decisao.json`, com motivo, família e escolha do usuário, também quando for "não reler", para não repetir a prova a cada abertura. Não gravar "não reler" quando o motivo foi algo que falta instalar.
  3. Levar a decisão a todos os que perguntam: `cli._read_book`, `gui.open_pdf`, `gui.read_scan`, `service.translate_pdf` e `_book_to_translate`, `textocr.readable`, `pending`, `left_unread`. Hoje o serviço chama `readable` de novo e releria o livro de quem disse "não".
  4. Trocar a camada só na cópia: `apply_redactions` com imagens e traços preservados, e a camada nova por cima. O PDF do usuário não muda.
  5. Guarda: página com texto visível fora da imagem mantém a camada antiga. Como segunda verificação, a página desenhada pode mudar em no máximo 0,05% dos pixels de tinta.
  6. Página com muita tinta e quase nenhum texto conta como não lida.
  7. Prosa: comparar só palavras conhecidas (seção 2); se a releitura da página perder mais de 3% delas, ou falhar, fica a camada antiga.
  8. Linha de comando: `--reread` e `--no-reread`.
  9. Família, decisão e divergências só são lidas de `ocr/<chave>/`. Hoje `reading()` aceita o anexo `ratica-diagrams.json` de qualquer PDF.
- **O que a janela diz**:

| Situação | Mensagem | Botões |
|---|---|---|
| Tudo instalado | "Este scan traz um texto com os lances estragados. Reler leva cerca de N minutos e pode ser pausado. O livro sai recomposto, em EPUB e PDF novo." | **Reler**, Usar como está |
| Falta a rede de glifos | A mesma primeira frase, e "Para reler com as figurinas falta a rede de glifos." | **Baixar e reler**, Usar como está |
| Falta o Tesseract | A mesma primeira frase, e "Para reler falta o Tesseract." | **Como instalar**, Usar como está |
| Falta a língua | "O Tesseract não tem os dados de (língua)." Não cair no inglês calado | **Como instalar**, Usar como está |

  N sai do tempo medido na própria prova.
- **Portão**: Aagaard, Yusupov 4 e *Vishy* chegam a 95% dos lances no gabarito; o texto extraído dos livros de letras sai idêntico; "Usar como está" e depois Traduzir mantém o mesmo `book.source`.
- **Reversão**: padrão "não reler".

### P8. Corrigir livros ClearScan no próprio leiaute
- **Contexto**: 7 dos 10 livros de figurina com camada ruim são ClearScan e passam por digitais. As letras impressas são o próprio texto visível: tirar a camada apaga a página (em *Minor Piece Endings*, a tinta de uma página cai de 18.881 para 1.191 pixels). O P7 não serve.
- **Caminho**: manter a página e corrigir o texto durante a extração, com a releitura da mesma linha, como `glyph_images.py` já faz com figurinas desenhadas.
- **O que um experimento de 4 páginas mostrou** (Nunn e Burgess): 606 de 607 palavras casadas por caixa; 513 de 520 lances relidos chegam a `extract`; o texto e as figurinas saem no lugar. Isso mede transporte, não acerto. Defeitos vistos: `(in order` → `n order`, `♘d3` → `♘d33`, `3 1 ♕h4` sem conserto, letras antigas sob as novas e letra menor em Burgess.
- **Arquivos**: `textocr.py`, `extract.py`, `chessfonts.py` (`ocr_layer` já reconhece as fontes `Fd…`; o produtor não serve, *Build Up* foi regravado por outro programa), testes.
- **Fazer**:
  1. Casar a linha inteira, com alinhamento de caracteres e corte só em fronteira de palavra. Lances, números, reticências e sinais vêm da releitura; a prosa fica da camada.
  2. **Negrito**: a fonte `Fd…` não diz o peso, e hoje a linha principal de Burgess sai fina. Deduzir o peso de cada fonte pela espessura do traço na página desenhada.
  3. Achar por que Burgess deixa letra antiga e reduz o corpo, antes de ligar o passo.
- **Portão**: *Secrets*, Karpov 1 e Burgess chegam a 95% dos lances no gabarito; nenhum caractere de prosa perdido ou repetido; nenhuma letra antiga sob a nova; corpo e número de blocos iguais aos de hoje; em 10 páginas vistas a olho, linha principal em negrito e variantes não; Euwe e Schiller com texto idêntico; *Build Up* coberto por página.
- **Reversão**: desligar a correção; o livro abre como hoje.

### P9. Roque com travessão
- **Contexto**: `notation._MOVE` e `glyph_ocr.MOVE_END` não aceitam `0—0`, que livros antigos imprimem.
- **Arquivos**: `notation.py`, `glyph_ocr.py`, testes.
- **Portão**: `0—0` e `0—0—0` protegidos na tradução; não piora os 12 livros.

### P10. Pacote do leitor de linha
- **Contexto**: `abbychess/leitor_de_linha.py` (137 linhas) lê uma tira de linha com o PP-OCRv6 small e dá caractere, confiança e posição.
- **Arquivos**: `src/ratica/line_ocr.py` (novo), `install.py`, `textocr.py` (`cache_path`), `pyproject.toml`, `uv.lock`, `packaging/ratica.spec`, `cli.py`, `gui.py`, `service.py`, testes.
- **Fazer**:
  1. Portar sem `cv2` nem `yaml`: o redimensionamento já existe em `glyph_ocr._bilinear`; do `inference.yml` só se lê `character_dict`.
  2. Baixar por `install.download`, do repositório `PaddlePaddle/PP-OCRv6_small_rec_onnx`, commit `b8f84f0b80c529de40b4fbb3544b84fa7233a513`:
     - `inference.onnx`, 21.159.378 bytes, SHA-256 `5435fd747c9e0efe15a96d0b378d5bd157e9492ed8fd80edf08f30d02fa24634`
     - `inference.yml`, 150.579 bytes, SHA-256 `ab078671bb49f06228eadccd34f1bb501e157f7a047095ffb943ba81512c77d1`
  3. Comando `ratica setup --line-reader` e botão na mesma tela dos outros modelos; o modelo entra na conta de espaço e na remoção (hoje só `*.gguf*`).
  4. `onnxruntime` importado só ao ler. Falha de importação volta à leitura de antes e aparece em `ratica fonts`.
  5. SHA do modelo e presença do `onnxruntime` na chave do cache.
  6. Línguas permitidas tiradas do alfabeto do modelo.
  7. Versão: testar `onnxruntime` 1.23.2 nas mesmas tiras e fixá-la se a saída for igual; é a que cobre macOS 13. Incluir `LICENSE` e `ThirdPartyNotices.txt` no instalador.
  8. `Ratica --selftest`, rodado pelo `release.yml` sobre o pacote congelado nos três sistemas: hoje nada abre o programa montado. No CI, um modelo sintético minúsculo.
- **Portão**: mesma saída que o original em 200 tiras; `--selftest` passa com e sem `onnxruntime` nos três sistemas, incluindo um Windows sem o VC++ instalado.

### P11. Escrever uma linha com outro número de palavras
- **Contexto**: `_Patch` troca o texto de um `TJ` por outro, um para um, com a posição e a largura da palavra antiga. Pôr uma linha inteira na primeira palavra estica a caixa até a borda e perde letras na extração.
- **Arquivos**: `glyph_ocr.py`, testes.
- **Fazer**: alinhar palavras velhas e novas; onde a contagem muda, escrever cada palavra com sua posição (`Td`) e largura (`Tz`), a partir da caixa ou da posição dada pelo leitor de linha.
- **Portão**: 1 palavra vira 3 e 3 viram 1, e `extract` devolve a linha única e na ordem; livro sem troca sai idêntico.

### P12. Escolha por linha
- **Contexto**: seção 2.1. Exige as duas redes: o PP-OCRv6 não escreve figurinas. Faltando uma, o passo não age.
- **Arquivos**: `src/ratica/line_choice.py` (novo), `glyph_ocr.py`, `textocr.py`, testes.
- **A regra medida**, para a linha `a` (hoje) e a linha `b` (PP-OCRv6 com as figurinas que a rede atual vê à esquerda de cada casa):

```
se a não tem token duvidoso:  fica a          # casa que não forma lance, ou "Rxfl", "bS"
bons, maus = lances bem formados e malformados de cada linha
melhor = maus(b) < maus(a) e bons(b) >= bons(a), ou bons(b) > bons(a) e maus(b) <= maus(a)
veto   = b tem casa sem peça onde a tem algo no lugar da peça ("2f1" contra "f1")
       ou b tem casa sem peça que a não tem
       ou b perde algum sinal de avaliação que a tem
se melhor e não veto:  fica b
senão: lance a lance, troca o malformado de a pelo bem formado de b na mesma casa,
       só se b traz a figurina ou a não tinha nada no lugar da peça, e sem perder sinal
```

- **Mudanças em relação ao que foi medido**: a linha `a` já vem com o P3; sinal de avaliação nunca vem do PP-OCRv6, que escreveu 41 ± a mais e nenhum ⩲; `:` de captura perdido conta como veto. Medir de novo com elas.
- **Divergência que nada decide**: fica `a`, e as duas leituras são guardadas para o P13.
- **Portão**, em `extract(cópia)`: no gabarito, ganho com piso do IC95 acima de 0 nos livros abaixo de 97%, e "nº errado" e "a mais" (lances e sinais) não sobem; não piora os nítidos; tempo por página até 1,5 vez o de hoje.
- **Reversão**: sem o pacote, o passo não age.

### P13. Leituras divergentes como sugestão
- **Contexto**: a divergência nasce por palavra na página; `legality.Suspect` aponta para o texto do bloco, já com linhas juntadas. `Part` guarda caixa de linha, não de palavra.
- **Arquivos**: `textocr.py`, `legality.py`, `corrections.py`, `gui.py`, testes.
- **Fazer**: gravar as divergências na cópia (página, caixa, leituras); em *Correct text…*, somá-las às opções da legalidade quando a página e o lance casam. O usuário decide.
- **Sem troca automática**: garantir menos de 1% de erro exigiria 300 trocas conferidas sem falha.
- **Não cobre**: notação descritiva.

### P14. Documentação, créditos e teste final
- **Fazer**: `ratica fonts` diz o que está instalado e o que falta; README, `docs/ARCHITECTURE.md`, traduções da janela, créditos; leitura única dos livros de teste.
- **Portão**: publicar os números como saírem. Se o teste final perder lances ou sinais para a versão anterior, a etapa não é publicada.

**Feito em 01/01/2027.** `bench/ocr.py draw|read|gold --final`; "antes" é a versão anterior ao P2 (`e12a936`). Nos sete
livros, 56 páginas digitais desenhadas como scan (4 densas e 4 por sorteio de cada um); no gabarito, as 8 folhas fechadas.

| Lances | antes | primeira leitura | com a correção abaixo |
|---|---|---|---|
| 7 livros, página nítida | 1782/1967 (90,6%) | 1752 (89,1%) | 1810 (92,0%) |
| 7 livros, página degradada | 1484/1967 (75,4%) | 1536 (78,1%) | 1605 (81,6%) |
| 8 folhas fechadas do gabarito | 875/936 (93,5%), 36 a mais | 897 (95,8%), 25 a mais | 897 (95,8%), 25 a mais |

- **A primeira leitura não passou no portão**: *300 Most Important Chess Positions* perdia 33 lances na página nítida. O P2
  o tomava por livro de letras, porque a rede duvida de todas as figurinas do desenho dele (nenhuma com 0,98). A família
  passou a contar também as vistas com 0,5 ou mais, com os cortes em 0,3 e 0,1: livros de letras medem até 0,04, e os de
  figurina 0,38 ou mais. Depois disso nenhum dos sete perde lance, número, sinal ou marca, e o portão do P2 foi repetido:
  zero figurina em 100 páginas de 10 livros de letras.
- **Por isso a última coluna não é mais um teste cego**: a correção foi feita olhando esse livro. Os outros seis e as folhas
  fechadas não entraram na regra, mas já foram lidos; um próximo teste final pede livros novos.
- O número para livro novo de figurina, em scan real, é o das folhas fechadas: 95,8%, abaixo dos 97,6% das abertas.
  *Vishy* segue o pior (26/35), sem mudança.
- Nas folhas fechadas os sinais de avaliação seguem fracos: 49 → 50 de 68, contra 89 de 99 nas abertas.
- O gabarito foi transcrito pelo Claude olhando as imagens, não por uma pessoa.
- **Conferência**: outra sessão recontou a tabela a partir das leituras salvas, sem reler os livros, e chegou aos mesmos
  números. O README traz o resultado das folhas fechadas e os créditos citam o ChessVisionOFF. O que está instalado e o que
  falta é dito por `ratica doctor`; `ratica fonts` segue listando só as fontes de diagrama.

## 6. Trilha à parte: partida em colunas

- Livros antigos (Bachmann 1899) imprimem os lances em blocos numerados lado a lado, e o Tesseract os lê fora de ordem. Reconhecer números em sequência na mesma margem e remontar número, brancas e pretas; `34. ......` vira "sem lance das brancas". Sem isso, a legalidade não acompanha essas partidas.

**Feito em 01/01/2027** (`scores.py`, chamado por `extract.py` nas páginas escaneadas). Cada coluna vira um bloco, na ordem
de leitura, e não se junta à prosa vizinha; nenhum número ou lance é corrigido. Em 10 páginas de Bachmann os blocos caem de
445 para cerca de 160. Em 30 páginas de cada livro escaneado da biblioteca, só marcou partidas de verdade (Brinckmann,
Kemeri, Болеславский, Mieses, Kmoch, Gutmayer) e nada nos outros nove. Resta: uma linha da ponta cujo número foi mal lido
pode ficar de fora, e uma nota curta ao lado do lance pode entrar na linha dele.
A legalidade também não acompanhava a notação longa: lia o `0-0` das pretas como número de lance e não sabia consertar
`Ba4-b8` em `Ba4-b3`. Corrigido; em 12 livros digitais ela segue mais lances (12.099 → 14.556), e os suspeitos falsos ficam
em 0,1% (11 → 15).

**Sinais fora do lance**: `src/ratica/glyph_images.py` já lê pela forma os sinais que são imagem pequena, com a mesma tabela de barras do `symbols.ts` do ruru-chess. Nada a trazer.

## 7. Licenças

| Origem | Licença | Uso aqui |
|---|---|---|
| Pesos da rede de glifos | Nenhuma; treino de origem não registrada | Uso pessoal, sem distribuir (P6) |
| PP-OCRv6 small (PaddlePaddle) | Apache-2.0 | Baixado pelo usuário; aviso nos créditos |
| `onnxruntime` | MIT | No instalador; aviso nos créditos |
| ruru-chess | GPL-3.0-or-later e AGPL-3.0 | Só ideias; se copiar código, manter os avisos |
| AbbyChessCraft, ChessVisionOFF | Sem arquivo de licença; são do dono | O dono libera o trecho portado sob AGPL-3.0-or-later |

## 8. Fora do plano, e por quê

- **Segunda rede de glifos**: medida em 2026-12-30, não melhora a página inteira.
- **Comitê do AbbyChessCraft**: não passou no portão G2 do próprio projeto; rótulos em parte gerados por modelo.
- **Classificador do ruru-chess**: 91,4% e 86,0% nos mesmos recortes, sem ganho sobre o atual.
- **Modelo de leiaute (PP-DocLayout-S)**: nenhuma perda medida aqui é de leiaute, fora as colunas da seção 6.
- **Trocar o Tesseract na prosa**: empate.
- **Votação por forma no livro inteiro** (ruru-chess, `figurines.ts` e `bookparse.ts`): agrupa as figurinas do livro pela forma e deixa os lances com uma só peça legal votarem o que cada grupo é. Boa ideia, mas a conferência de 5 páginas não achou peça trocada por outra. Reabrir se o gabarito mostrar esse erro.
- **Achatar livros ClearScan em imagem**: perde leiaute, links e marcadores, e *Build Up* passaria de 54 MB para cerca de 0,8 GB.
- **`WORD_SURE` 0,7**: perde lances e sinais na página nítida, com que a maioria dos livros reais se parece.

## 9. Histórico das revisões

Os números dos passos são os da versão atual.

| Rodada | Crítico | O que mudou |
|---|---|---|
| 1 | Diagramação e livros de xadrez | Famílias de notação na régua e nos portões; correção do defeito em russo; veto de peça na escolha por linha, que derruba os lances inventados de 145 para 91; cirílico fora do PP-OCRv6; camadas medidas de novo com a língua certa e lance inteiro (o *Kemeri* é alemão); colunas e roque com travessão; `WORD_SURE` 0,7 reprovado |
| 2 | Engenharia de software | Novo P4 (reler apagava correções feitas à mão) e P5 (parar perdia tudo); decisão de reler guardada e levada a quem traduz; ClearScan sai da linha principal, porque tirar a camada apaga a página; novo P11 (a escrita da linha não cabia em `_Patch`); árbitro começa só como sugestão; limiar junta-se ao P2; régua dividida para não travar o conserto do russo |
| 3 | Medição e aprendizado de máquina | Escolha por linha escrita como foi medida, com sinais preservados, e ganho contado sobre o P2: +5,7 pontos, não +8,8; leitor de linha vai para trás do portão G3, porque 11 de 16 livros reais se parecem com a página nítida; ClearScan sobe para a etapa 2; tabela 2.2 refeita numa só corrida (a anterior misturava dois filtros de página); gabarito de scans orçado, porque os PGN não servem; teste final com livros nomeados; portões com unidade e *n* mínimo |
| 4 | Produto, distribuição e livro que sai | Novo P6: a rede de glifos não chega a ninguém além do dono e o treino não tem origem registrada; ClearScan corrigido no próprio leiaute, com experimento e com o negrito da linha principal; mensagens da janela para cada peça que falta; piso absoluto na prova de releitura; decisão por página; limites para PDF hostil; versão do `onnxruntime` que cobre macOS 13; autoteste do instalador; destino dos PRs; cortados o caminho de achatar, a troca automática e a votação por forma |
| 5 | Executor que só tem este documento | Novo P3: os sinais de avaliação eram medidos, mas nenhum passo os consertava; critério para descobrir a família; ligação entre trabalho e cópia no P4; páginas que falham no P5; régua separada do gabarito e saída para o caso de ele não ser feito; mínimo de lances por portão; ramo e destino dos PRs; scripts guardados em `bench/ocr_medicoes/`; termos definidos |

## 10. Arquivos dos livros

Todos em `C:/Python-Chess2/ChessVisionOFF_Puro/PDF`, achados por parte do nome:

| No plano | No nome do arquivo |
|---|---|
| Aagaard | `A Matter of Endgame Technique` |
| O outro Aagaard da 2.3 | `Excelling at chess calculation` |
| *Practical Chess Defence* | `AAGAARD - Practical Chess Defence` |
| Yusupov 4 | `El_metodo_Yusupov_4` |
| *Build Up* | `Build Up Your Chess (all volumes).pdf` |
| *Vishy* | `Vishy_Anand_Great_Chess_Combinations` |
| Karpov 1 e 2 | `World Champions-1`, `World Champions-2` |
| Nunn | `Secrets of Minor Piece Endings`, `Secrets of Pawnless Endings` |
| *Secrets* | `Secrets of Chess Training` |
| Burgess | `The Gambit Book of Instructive` |
| Gallagher, Flores Rios, Silman | `King's Gambit`, `Chess Structures`, `Complete Book of Chess Strategy` |
| Estrin | `Bauernopfer in der Eroeffnung` |

Os do teste final estão em `PDF Digitais`; o *300 Most Important Chess Positions* é o de Engqvist, não o de táticas de 2020.
