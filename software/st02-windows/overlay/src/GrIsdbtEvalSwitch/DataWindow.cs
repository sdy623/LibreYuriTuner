using System.IO.MemoryMappedFiles;
using System.Text.Json;

namespace GrIsdbtEvalSwitch;

// No file-backed mapping. The packet writer cannot block the viewer on the parser.
internal sealed class DataWindow : IDisposable
{
    private const int Offset=8200, Capacity=65536, ReadyOffset=Offset+Capacity*188, Size=ReadyOffset+4;
    private readonly MemoryMappedFile _map;
    private readonly MemoryMappedViewAccessor _view;
    private bool _closed;
    internal bool Ready => !_closed && _view.ReadInt32(ReadyOffset)==1;
    public DataWindow(string request)
    {
        var id=Path.GetFileName(Path.GetDirectoryName(request));
        _map=MemoryMappedFile.CreateNew(@"Local\YuriBML-"+id, Size);
        _view=_map.CreateViewAccessor();
    }
    private unsafe bool State(int from,int to)
    {
        byte* bytes=null;
        _view.SafeMemoryMappedViewHandle.AcquirePointer(ref bytes);
        try {return Interlocked.CompareExchange(ref *(int*)bytes,to,from)==from;}
        finally {_view.SafeMemoryMappedViewHandle.ReleasePointer();}
    }
    private void Disarm()
    {
        if(_closed)return;
        for(int i=0;i<10000;i++){
            if(State(1,0)||State(3,0)||State(0,0))return;
            Thread.SpinWait(32);
        }
        throw new InvalidDataException("Busy data bank");
    }
    public async Task<byte[]> CollectAsync(JsonElement transport,Func<bool> current,CancellationToken token)
    {
        if(!Ready)throw new InvalidDataException("The TVTest data viewer tap is not ready.");
        Disarm();
        var mask=new byte[8192];
        mask[0]=1;
        var pmt=transport.GetProperty("pmt_pid").GetInt32();
        if(pmt is < 16 or > 8190)throw new InvalidDataException();
        mask[pmt]=1;
        var data=0;
        foreach(var item in transport.GetProperty("pids").EnumerateArray()){
            if(item.GetProperty("role").GetString()!="dsmcc")continue;
            int pid=item.GetProperty("pid").GetInt32();
            if(pid is <16 or >8190 || pid==pmt)throw new InvalidDataException();
            mask[pid]=1;
            data++;
        }
        if(data==0)throw new InvalidDataException();
        _view.WriteArray(8,mask,0,mask.Length);
        _view.Write(4,0);
        if(!State(0,1))throw new InvalidDataException();
        try {
            for(int step=0;step<120;step++){
                await Task.Delay(250,token);
                if(_closed || !current())throw new OperationCanceledException();
                if(_view.ReadInt32(0)==3)break;
            }
        } finally {Disarm();}
        int count=_view.ReadInt32(4);
        if(count<=0 || count>Capacity)throw new InvalidDataException();
        var buffer=new byte[count*188];
        _view.ReadArray(Offset,buffer,0,buffer.Length);
        return buffer;
    }
    public void Dispose()
    {
        if(_closed)return;
        try {Disarm();}
        finally {_closed=true;_view.Dispose();_map.Dispose();}
    }
}
