from sqlalchemy import bindparam, select
from sqlalchemy.dialects.sqlite import insert
from ..models import AIModel, Provider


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
