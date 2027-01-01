# Scripts das medições de `docs/PLANO_OCR_XADREZ.md`

São os scripts dos experimentos como foram usados, guardados para o passo P1 aproveitar as regras. Não são a régua final: têm caminhos desta máquina, guardam os resultados na própria pasta e dependem dos livros e dos modelos locais. O `.gitignore` deixa passar só os `.py`; imagem e texto de livro ficam fora do git.

| Script | O que faz |
|---|---|
| `etapa1.py` | Desenha as páginas, cria a versão degradada e lê com Tesseract e rede de glifos |
| `etapa2.py`, `combina.py` | Lê as linhas com o PP-OCRv6 e põe as figurinas da rede atual |
| `placar.py` | Conta lances, prosa e sinais |
| `base05.py` | Leitura do passo P2 |
| `escolhe.py`, `escolhe2.py`, `escolhe3.py`, `escolhe3b.py` | Regra da escolha por linha; a final é `escolhe3.py` sobre hoje e `escolhe3b.py` sobre o P2 |
| `sinais_separados.py`, `sinais_cauda.py`, `sinais_com_escolha.py` | Sinais de avaliação separados das marcas; regra do passo P3 |
| `familia.py` | Taxa de figurina por família de livro |
| `varre.py`, `soma.py`, `esc.py` | Limiares `SURE` e `WORD_SURE` |
| `g3.py` | Portão G3: a regra do P12 no gabarito de scans, contra a leitura de hoje |
| `camada2.py`, `camada3.py`, `scans.py` | Livros reais: camada de terceiros contra releitura |

`placar.py` conta letra de peça e figurina como diferentes; `escolhe2.py` as iguala antes de contar. As tabelas do plano igualam. `familia.py` e o começo de `sinais_com_escolha.py` pedem páginas que não foram guardadas.
