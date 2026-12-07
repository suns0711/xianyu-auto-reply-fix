"""本地发货数据管理与 API 卡券读取接口。"""

from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from utils.local_delivery import LocalDeliveryStore


class DeliveryEntryIn(BaseModel):
    sku: str = Field(min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=10000)
    enabled: bool = True
    valid_from: Optional[str] = Field(default=None, max_length=40)
    valid_until: Optional[str] = Field(default=None, max_length=40)


class DeliveryResolveIn(BaseModel):
    sku: str = Field(min_length=1, max_length=100)


def create_local_delivery_router(database, get_current_user):
    router = APIRouter(prefix='/api/local-delivery', tags=['本地发货数据'])
    store = LocalDeliveryStore(database)
    no_cache = {'Cache-Control': 'no-store'}

    def resolve(user_id, sku):
        try:
            return JSONResponse(store.resolve(user_id, sku), headers=no_cache)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc), headers=no_cache) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc), headers=no_cache) from exc

    @router.get('/settings')
    def settings(user=Depends(get_current_user)):
        return JSONResponse(store.settings(user['user_id']), headers=no_cache)

    @router.post('/settings/rotate-key')
    def rotate_key(user=Depends(get_current_user)):
        return JSONResponse(store.settings(user['user_id'], rotate=True), headers=no_cache)

    @router.get('/entries')
    def entries(user=Depends(get_current_user)):
        return JSONResponse({'entries': store.entries(user['user_id'])}, headers=no_cache)

    def save_entry(data, user, entry_id=None):
        try:
            return JSONResponse(store.save(user['user_id'], data.model_dump(), entry_id), headers=no_cache)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post('/entries')
    def create_entry(data: DeliveryEntryIn, user=Depends(get_current_user)):
        return save_entry(data, user)

    @router.put('/entries/{entry_id}')
    def update_entry(entry_id: int, data: DeliveryEntryIn, user=Depends(get_current_user)):
        return save_entry(data, user, entry_id)

    @router.delete('/entries/{entry_id}')
    def delete_entry(entry_id: int, user=Depends(get_current_user)):
        if not store.delete(user['user_id'], entry_id):
            raise HTTPException(status_code=404, detail='发货数据不存在')
        return {'success': True}

    @router.get('/preview')
    def preview(sku: str = Query(min_length=1, max_length=100), user=Depends(get_current_user)):
        return resolve(user['user_id'], sku)

    def authorize(user_id, key):
        if not store.authorize(user_id, key):
            raise HTTPException(status_code=401, detail='发货接口密钥无效', headers=no_cache)

    @router.get('/resolve/{user_id}')
    def resolve_get(user_id: int, sku: str = Query(min_length=1, max_length=100),
                    key: Optional[str] = Header(default=None, alias='X-Delivery-Key')):
        authorize(user_id, key)
        return resolve(user_id, sku)

    @router.post('/resolve/{user_id}')
    def resolve_post(user_id: int, data: DeliveryResolveIn,
                     key: Optional[str] = Header(default=None, alias='X-Delivery-Key')):
        authorize(user_id, key)
        return resolve(user_id, data.sku)

    return router
