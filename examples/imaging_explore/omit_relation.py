"""对照实验。只在独立 CLI 进程内移除一条关系，不修改 OWL 文件或数据库。"""
import argparse
import asyncio
from dataclasses import replace

from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.imaging_routes import ontology
from chatbi_demo_agent.workflow import DemoAgentWorkflow


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("relation")
    parser.add_argument("question")
    args = parser.parse_args()
    domain = ontology()
    predicates = dict(domain.schema.predicates)
    del predicates[args.relation]
    domain.schema = replace(domain.schema, predicates=predicates)
    workflow = DemoAgentWorkflow(replace(DemoAgentConfig.from_env(), read_only=True))
    result = asyncio.run(workflow.run(args.question, explore=True))
    print(result.model_dump_json(indent=2))
