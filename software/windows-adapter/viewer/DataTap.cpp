#include <windows.h>
#include <oleauto.h>
#include <atomic>
#include <cstring>
#include "sdk/TVTestInterface.h"
#define TVTEST_PLUGIN_CLASS_IMPLEMENT
#include "sdk/TVTestPlugin.h"
#include "carousel_bank.h"

namespace {
constexpr wchar_t ProcessorName[]=L"Yuri BML viewer tap";
const GUID ProcessorGuid={0xb5157784,0x16c1,0x46a1,{0xa9,0x76,0x88,0x21,0x14,0x92,0x27,0xb0}};
class DataTap final : public TVTest::Interface::ITSProcessor {
    HANDLE mapping=nullptr;
    CarouselBank *bank=nullptr;
    SRWLOCK output_lock_=SRWLOCK_INIT;
    TVTest::Interface::ITSOutput *output_=nullptr;
    std::atomic<ULONG> reference_count_{1};
    std::atomic<bool> processing_enabled_{true};
    std::atomic<WORD> active_service_id_{0};
    ~DataTap() {
        StopStreaming();
        if(bank)UnmapViewOfFile(bank);
        if(mapping)CloseHandle(mapping);
    }
public:
    DataTap(){
        wchar_t name[80]{};
        DWORD n=GetEnvironmentVariableW(L"LIBREYURI_DATA_MAP",name,80);
        if(n && n<80 && wcsncmp(name,L"Local\\YuriBML-",14)==0) {
            mapping=OpenFileMappingW(FILE_MAP_WRITE,FALSE,name);
            if(mapping)bank=static_cast<CarouselBank*>(MapViewOfFile(mapping,FILE_MAP_WRITE,0,0,sizeof(CarouselBank)));
        }
    }
    // TVTest owns both the input and the forwarded packet. Never edit either.
    HRESULT STDMETHODCALLTYPE InputPacket(TVTest::Interface::ITSPacket *packet) override {
        if(!packet)return E_POINTER;
        ULONG size=0;
        BYTE *p=nullptr;
        if(bank && processing_enabled_.load(std::memory_order_relaxed) &&
           SUCCEEDED(packet->GetSize(&size)) && size==188 && SUCCEEDED(packet->GetData(&p)) && p)
            bank->accept(p);
        AcquireSRWLockShared(&output_lock_);
        HRESULT result=output_?output_->OutputPacket(packet):S_FALSE;
        ReleaseSRWLockShared(&output_lock_);
        return result;
    }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void **object) override {
        if (object == nullptr)
            return E_POINTER;
        *object = nullptr;
        if (riid == IID_IUnknown || riid == __uuidof(TVTest::Interface::ITSProcessor)) {
            *object = static_cast<TVTest::Interface::ITSProcessor *>(this);
            AddRef();
            return S_OK;
        }
        return E_NOINTERFACE;
    }

    ULONG STDMETHODCALLTYPE AddRef() override {
        return reference_count_.fetch_add(1, std::memory_order_relaxed) + 1;
    }

    ULONG STDMETHODCALLTYPE Release() override {
        const ULONG remaining = reference_count_.fetch_sub(1, std::memory_order_acq_rel) - 1;
        if (remaining == 0)
            delete this;
        return remaining;
    }

    HRESULT STDMETHODCALLTYPE GetGuid(GUID *guid) override {
        if (guid == nullptr)
            return E_POINTER;
        *guid = ProcessorGuid;
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE GetName(BSTR *name) override {
        if (name == nullptr)
            return E_POINTER;
        *name = SysAllocString(ProcessorName);
        return *name != nullptr ? S_OK : E_OUTOFMEMORY;
    }

    HRESULT STDMETHODCALLTYPE Initialize(TVTest::Interface::IStreamingClient *) override {
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE Finalize() override {
        return StopStreaming();
    }

    HRESULT STDMETHODCALLTYPE StartStreaming(TVTest::Interface::ITSOutput *output) override {
        if (output == nullptr)
            return E_POINTER;
        AcquireSRWLockExclusive(&output_lock_);
        if (output_ != nullptr)
            output_->Release();
        output_ = output;
        output_->AddRef();
        ReleaseSRWLockExclusive(&output_lock_);
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE StopStreaming() override {
        AcquireSRWLockExclusive(&output_lock_);
        if (output_ != nullptr) {
            output_->Release();
            output_ = nullptr;
        }
        ReleaseSRWLockExclusive(&output_lock_);
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE Reset() override {
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE SetEnableProcessing(BOOL enable) override {
        processing_enabled_.store(enable != FALSE, std::memory_order_release);
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE GetEnableProcessing(BOOL *enable) override {
        if (enable == nullptr)
            return E_POINTER;
        *enable = processing_enabled_.load(std::memory_order_acquire) ? TRUE : FALSE;
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE SetActiveServiceID(WORD service_id) override {
        active_service_id_.store(service_id, std::memory_order_release);
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE GetActiveServiceID(WORD *service_id) override {
        if (service_id == nullptr)
            return E_POINTER;
        *service_id = active_service_id_.load(std::memory_order_acquire);
        return S_OK;
    }


};
class BmlPlugin final : public TVTest::CTVTestPlugin {
    DataTap *tap=nullptr;
public:
    bool GetPluginInfo(TVTest::PluginInfo *info) override {
        if(!info)return false;
        info->Type=TVTest::PLUGIN_TYPE_NORMAL;
        info->Flags=TVTest::PLUGIN_FLAG_ENABLEDEFAULT;
        info->pszPluginName=ProcessorName;
        info->pszCopyright=L"LibreYuriDTV contributors";
        info->pszDescription=L"Read-only clear DSM-CC viewer tap";
        return true;
    }
    bool Initialize() override {
        tap=new DataTap;
        TVTest::TSProcessorInfo info{};
        info.Size=sizeof(info);
        info.Flags=TVTest::TS_PROCESSOR_FLAG_NONE;
        info.pTSProcessor=tap;
        info.ConnectPosition=TVTest::TS_PROCESSOR_CONNECT_POSITION_VIEWER;
        if(m_pApp->RegisterTSProcessor(&info))return true;
        Finalize();
        return false;
    }
    bool Finalize() override {
        if(tap){tap->Release();tap=nullptr;}
        return true;
    }
};
}
TVTest::CTVTestPlugin *CreatePluginClass(){return new BmlPlugin();}
