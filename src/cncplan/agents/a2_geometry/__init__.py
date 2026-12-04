"""A2. Извлекает геометрию STEP и связывает её с требованиями A02."""

from typing import TYPE_CHECKING

from cncplan.contracts.common import Envelope, Question
from cncplan.contracts.geometry import Dimensions, Feature, GeometryReport
from cncplan.io.kit_loader import Kit, source_ref

from .brep import AXES, extract_geometry
from .matching import match

if TYPE_CHECKING:
    from cncplan.orchestrator.runner import RunContext


def analyze_kit(kit: Kit) -> Envelope[GeometryReport]:
    """Собирает измеренную геометрию, ссылки на исходные данные и вопросы."""
    path = kit.path("step")
    step = source_ref(path)
    if step.sha256 != kit.files["step"].sha256:
        raise ValueError(f"A2: STEP {path.name} изменился после загрузки комплекта")
    part, volume, elements = extract_geometry(path)
    indexed = {f"F{index:03d}": element for index, element in enumerate(elements, 1)}
    features = [
        Feature(
            fid=fid,
            kind=element.kind,
            dims=element.dims,
            position=element.position,
            access_dirs=list(element.access_dirs),
        )
        for fid, element in indexed.items()
    ]
    links, references, unmatched_features, unmatched_requirements = match(
        indexed, kit.requirements, part
    )
    questions = [
        Question(
            qid=f"A2-{fid}",
            origin_agent="A2",
            severity="warn",
            text=(
                f"Уточните форму и привязку к A02 для нераспознанного элемента STEP {fid}."
                if indexed[fid].kind == "unknown"
                else f"Уточните, какие требования A02 относятся к элементу STEP {fid}."
            ),
        )
        for fid in unmatched_features
    ]
    if unmatched_requirements:
        questions.append(
            Question(
                qid="A2-unmatched-requirements",
                origin_agent="A2",
                severity="warn",
                text=f"Уточните привязку требований A02 к STEP: {', '.join(unmatched_requirements)}.",
            )
        )
    a02 = kit.files["A02"]
    source_rows = sorted(
        {rq for link in links for rq in link.requirement_ids}
        | {rq for ids in references.values() for rq in ids}
    )
    payload = GeometryReport(
        step_sha256=step.sha256,
        units="mm",
        bbox=Dimensions(**dict(zip(AXES, part.size()))),
        features=features,
        links=links,
        datum={
            "A": "z=0",
            "B": "x=0",
            "C": "y=0",
            "method": "bbox_min",
            "translation": [-coordinate for coordinate in part.lower],
        },
        volume_mm3=volume,
        reference_requirements=references,
        unmatched_features=unmatched_features,
        unmatched_requirements=unmatched_requirements,
        source_summary={
            "files": [step.model_dump(), a02.model_dump()],
            "rows": [a02.at(rq).model_dump() for rq in source_rows],
        },
    )
    return Envelope[GeometryReport](
        agent="A2",
        version="0.1",
        payload=payload,
        questions=questions,
        sources=[step, a02],
    )


def run(ctx: "RunContext") -> Envelope[GeometryReport]:
    """Входная точка A2 для существующего раннера."""
    return analyze_kit(ctx.kit)
