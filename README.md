# Simulador de Filas para Reservas em Restaurante

Aplicação web completa (backend + frontend) para simular, em tempo real, o impacto de reservas de mesa em restaurante tipo buffet.

## O que está implementado

- Backend em `FastAPI` com motor de simulação por eventos discretos.
- Modelo de chegada de clientes com **Poisson não homogêneo (NHPP)**:
  - taxa `piecewise` por faixa horária, ou
  - taxa `double_peak` (gaussiana com dois picos).
- Segunda função modulando a taxa de chegada (função sobre função):
  - `sinusoidal` ou
  - `random_walk` (Cox-like).
- Probabilidade de reserva variando por horário.
- Clientes sozinhos ou em grupos com distribuição configurável.
- Mesas de capacidades diferentes (2, 4, 6, 8...).
- Fila para mesa e fila no buffet.
- Tempo de buffet quase constante (com jitter opcional).
- Tempo de refeição com distribuição configurável (`uniform`, `triangular`, `lognormal`, `gamma`).
- Simulação em tempo real via WebSocket, com aceleração (`1x`, `2x`, `3x`, ...).
- Modo sem visualização (headless) para relatório rápido.
- Gráficos em tempo real e relatório final (inclui segmentação `reservado` vs `walk-in`).
- Suporte a Monte Carlo (múltiplas réplicas) com agregação estatística.

## Estrutura

- `app/main.py`: API HTTP + WebSocket.
- `app/models.py`: schemas de configuração.
- `app/simulator.py`: motor da simulação.
- `static/index.html`: interface e painel de parâmetros.
- `static/styles.css`: layout/estilo responsivo.
- `static/app.js`: integração frontend/backend, animação de partículas, gráficos.

## Como rodar

1. Instale dependências:

```bash
python -m pip install -r requirements.txt
```

2. Inicie o servidor:

```bash
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

3. Abra:

```text
http://localhost:8000
```

## Endpoints

- `GET /api/default-config`  
  Retorna configuração base.

- `POST /api/simulate`  
  Executa simulação headless (opcionalmente com Monte Carlo).

- `WS /ws/simulate`  
  Streaming da simulação em tempo real (snapshots).

## Observações de modelagem

- O modelo recomendado para chegadas é NHPP com taxa por horário (`piecewise`) por ser simples, interpretável e forte para operações de serviço com demanda variável no tempo.
- O modulador (`sinusoidal`/`random_walk`) permite representar variações finas não capturadas apenas por blocos horários.
- A priorização de reservas pode ser ativada/desativada para avaliar impacto operacional.

## Referências usadas para escolha do modelo

- Ross, S. M. sobre filas com chegadas Poisson não estacionárias (base para \(M_t/G/\cdot\)):  
  https://www.cambridge.org/core/journals/journal-of-applied-probability/article/average-delay-in-queues-with-nonstationary-poisson-arrivals/267BF6FF86F585CF37F1790EF43544B2
- Eick, Massey, Whitt (Operations Research, 1993) sobre processo de chegada não homogêneo e efeito temporal da taxa:  
  https://EconPapers.repec.org/RePEc:inm:oropre:v:41:y:1993:i:4:p:731-742
- Shen & Huang (2008) para previsão de perfis de taxa em processos de Poisson não homogêneos em sistemas de serviço:  
  https://arxiv.org/abs/0807.4071
- Modelo de referência para alocação de mesas em restaurante (grupo, menor mesa possível, taxa de chegada):  
  https://simopt.readthedocs.io/en/latest/models/tableallocation.html
