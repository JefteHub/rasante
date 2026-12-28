# Rasante

[English](README.md) | **Português**

Uma barra flutuante para o Windows que vê a sua tela e usa o mouse e o teclado por você. Você escreve o que quer, ele faz, e para no instante em que você mexe no mouse.

![A barra em três momentos e o painel de ajustes](docs/barra.png)

## Instalar

Precisa de Windows 10 (2004 ou mais novo) ou 11 e do [Python 3.11](https://www.python.org/downloads/release/python-3119/).

1. Baixe este repositório (botão **Code**, depois **Download ZIP**) e extraia.
2. Abra `Rasante.bat`. Na primeira vez ele instala o que falta.
3. No painel que aparece, escolha como o Rasante vai pensar.

| | Neste PC | Por API |
|---|---|---|
| Custo | Nenhum | Cobrado pelo serviço |
| Precisa de | Placa de vídeo com Vulkan e de 1,9 a 6,6 GB de disco | Uma chave da OpenRouter, da SiliconFlow ou de outro serviço compatível com OpenAI |
| Imagens da tela | Ficam no computador | As da janela em uso vão para o serviço |

Para trocar depois, passe o mouse na barra e clique na engrenagem.

## Usar

| Você | Rasante |
|---|---|
| Clica na barra, ou `Ctrl+Alt+Espaço`, e escreve | Começa |
| Mexe no mouse, clica ou digita em um programa | Solta tudo na hora e volta quando você para |
| Aperta `Esc` duas vezes, ou ■ | Para e lembra a tarefa. ▶ retoma |
| "me mostre onde fica…" | Circula na tela e explica, sem clicar |
| "mouse mais devagar", "lembre que…", "esqueça tudo" | Ajusta a si mesmo |

## Antes de confiar tarefas a ele

- Ele erra. Os modelos locais são pequenos, então acompanhe o que ele faz.
- Ele pede confirmação antes de enviar, publicar, excluir, pagar ou usar o terminal, e não digita em campos de senha. O reconhecimento é pelo nome do botão: um botão só com ícone pode escapar.
- Texto que aparece na tela pode tentar enganar o modelo. Evite deixá-lo sozinho em páginas que você não conhece.
- A chave fica em texto simples no arquivo `.env`, nesta pasta. Não compartilhe esse arquivo.
- No modo por API há um limite de gasto por sessão, de US$ 0,50. Mude com `RASANTE_LIMITE_USD` no `.env`. Em serviços que não informam o custo, o valor é uma estimativa.

## Como funciona

Captura a janela, manda a imagem e os nomes dos controles ao modelo e executa cada comando assim que ele termina de ser escrito. Depois olha o resultado e decide de novo. Não há roteiro pronto para nenhum site ou jogo.

| Arquivo em `rasante/` | Papel |
|---|---|
| `barra.py`, `ajustes.py`, `cursor.py` | O que aparece na tela |
| `olhos.py`, `ocr.py`, `mapa.py`, `memoria.py` | Captura, leitura da janela e cenas recentes |
| `cerebro.py`, `llm.py`, `nuvem.py`, `local.py` | Modelo local, serviços por API, downloads |
| `sessao.py`, `comandos.py` | O ciclo e as regras de confirmação |
| `maos.py` | Mouse, teclado e a detecção de que você assumiu |

Testes, que não mexem no seu mouse:

    .venv311\Scripts\python -m pip install pytest
    .venv311\Scripts\python -m pytest tests

## Créditos

Os modelos são baixados de quem os publica e têm licença própria: [GUI-Owl 1.5](https://huggingface.co/mradermacher/GUI-Owl-1.5-4B-Instruct-GGUF) (MIT) e [Qwen3.5 9B](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF) (Apache 2.0). Eles rodam no [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT). Parte do ciclo segue ideias do [MiniSkydive](https://github.com/MiG-NJU/MiniSkydive).

Código sob a licença MIT.
