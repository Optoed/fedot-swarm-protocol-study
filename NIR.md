# FEDOT.Swarm · SA-Bench

**Пётр Стеклянников · Университет ИТМО · НИР первого семестра**  
[English](#english)

## Качество и стоимость воспроизведения научного метода при разных способах организации агентов

На одной статье из SA-Bench я сравнил три режима работы агентов. Один агент выполнял задачу целиком. В цепочке роли аналитика, разработчика и проверяющего задали заранее. В рое FEDOT.Swarm метаагент подбирал роли по тексту статьи.

- **[Видеопрезентация проекта](https://youtu.be/LSkhSssKTIw)**. Демонстрация работы роя на задаче *Stochastic Interpolants* из PaperBench.
- **[Препринт FEDOT.Swarm для AAAI-27 Demo](./paper/FEDOT-Swarm-preprint.pdf)**. В таблице 1 приведены результаты трёх режимов на задаче `avg-reward-pg` из SA-Bench.
- **[Литературный обзор](https://github.com/Optoed/agent-protocols-literature/blob/main/LITERATURE_REVIEW.md)**. Как системы выбирают роли и организуют взаимодействие агентов.
- **[Код и инструкция по воспроизведению](./experiments/sa-bench/initial/README.md)**. Как проверить оценки и расходы, запустить сохранённые решения в Docker и провести новую серию экспериментов.
- **[Репозиторий FEDOT.Swarm](https://github.com/ITMO-NSS-team/FEDOT.Swarm)**. Исходный код платформы.

В препринте указаны средние по трём запускам каждого режима. В [архиве оценок](./experiments/sa-bench/initial/initial.json) сохранилось по одной реализации на режим. По этим данным можно проверить расчёт баллов и расходов для отдельных решений. Оценить разброс между запусками по ним нельзя.

## English

**Petr Stekliannikov · ITMO University · First-semester research internship**

### The cost and accuracy of implementing a scientific method with one agent, a fixed chain or a swarm

I compared three setups on one SA-Bench paper. A single agent handled the entire task. The fixed chain used an analyst, a developer and a reviewer. In FEDOT.Swarm, a meta-agent selected roles based on the paper.

- **[Video presentation and swarm demo](https://youtu.be/LSkhSssKTIw)**. The demo shows the swarm working on the *Stochastic Interpolants* task from PaperBench.
- **[FEDOT.Swarm preprint for AAAI-27 Demo](./paper/FEDOT-Swarm-preprint.pdf)**. Table 1 reports results for all three setups on the `avg-reward-pg` task from SA-Bench.
- **[Literature review](https://github.com/Optoed/agent-protocols-literature/blob/main/LITERATURE_REVIEW.md)**. How systems select roles and coordinate agents.
- **[Code and reproduction guide](./experiments/sa-bench/initial/README.md)**. Check scores and costs, run saved solutions in Docker or start a new series of experiments.
- **[FEDOT.Swarm repository](https://github.com/ITMO-NSS-team/FEDOT.Swarm)**. Source code for the platform.

The preprint reports the mean of three runs per setup. The [archived scores](./experiments/sa-bench/initial/initial.json) cover one implementation per setup. They support verification of individual scores and costs. Estimating run-to-run variation would require the full set of runs.
