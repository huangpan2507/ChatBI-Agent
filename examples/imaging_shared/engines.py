"""相同的正向规则、证据事件和输出格式。proofs 存相邻前提，可向下追溯到 supports。"""


class PythonSession:
    def __init__(self, rules):
        self.rules = rules
        self.active = {}
        self.facts = set()

    def change(self, add, remove):
        for key in remove:
            del self.active[key]
        self.active.update(add)
        facts = set(self.active.values())
        # 只为本例实现无变量的正向规则。每次从剩余证据重算，保留所有满足的证明。
        proofs = {}
        while True:
            before = len(facts)
            for rule, (needs, result) in self.rules.items():
                if facts.issuperset(needs):
                    facts.add(result)
                    proofs.setdefault(result, {})[rule] = needs
            if len(facts) == before:
                break
        added, lost = facts - self.facts, self.facts - facts
        self.facts = facts
        return sorted(added), sorted(lost), {
            f: dict(sources=sorted(k for k, v in self.active.items() if v == f), via=proofs.get(f, {}))
            for f in sorted(facts)
        }


class SemanticaSession:
    def __init__(self, rules):
        from semantica.reasoning import Rule, TruthMaintenanceSession
        self.session = TruthMaintenanceSession(rules=[
            Rule(rule_id=k, name=k, conditions=needs, conclusion=result)
            for k, (needs, result) in rules.items()
        ])

    def change(self, add, remove):
        from semantica.reasoning import FactSupport
        delta = self.session.apply(assertions=[FactSupport(k, v) for k, v in add.items()], retractions=remove)
        proofs = {}
        for f in sorted(self.session.facts):
            info = self.session.explain(f)
            proofs[f] = dict(sources=list(info.explicit_support_ids),
                             via={d.rule_id: list(d.premises) for d in info.derivations})
        return sorted(delta.added_facts), sorted(delta.removed_facts), proofs
