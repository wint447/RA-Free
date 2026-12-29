from sqlalchemy import bindparam, select
from sqlalchemy.dialects.sqlite import insert
from ..models import AIModel, ModelSettings, Provider


MODEL_ID = select(AIModel.id).join(AIModel.provider).where(
    Provider.code == bindparam("provider"), AIModel.name == bindparam("model"))


# 기존 모델을 재사용하고 최초 등록 시 동시 요청의 중복을 방지한다.
def resolve(db, provider, name):
    params = dict(provider=provider, model=name)
    model_id = db.connection().scalar(MODEL_ID, params)
    if model_id is None:
        provider_id = db.execute(select(Provider.id).where(Provider.code == provider)).scalar_one()
        db.execute(insert(AIModel).values(provider_id=provider_id, name=name)
                   .on_conflict_do_nothing(index_elements=["provider_id", "name"]))
        model_id = db.connection().execute(MODEL_ID, params).scalar_one()
    return model_id


# 실제 입력이 추정보다 많았으면 다음 요청부터 넉넉하게 계산하도록 보정값만 올린다.
def raise_scale(db, model_id, estimated, actual):
    row = db.get(ModelSettings, model_id)
    if row and actual and actual > estimated > 0:
        row.token_scale = min(4.0, round((row.token_scale or 1.0) * actual / estimated * 1.05, 3))
