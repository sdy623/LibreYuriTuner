//! 3 x 16 slots, all-local synthetic content. No RF access.
use isdb_frontend::shape::Shaper;
use isdbs_core::{combination::Combination,frame::FRAME_SYMBOLS,tmcc::TmccInfo};
use isdbs_phy::{frontend,tx::{Transmitter,NULL_PACKET}};
use num_complex::Complex32;
use std::{fs,io::{BufWriter,Write}};

fn main(){
    let ids = [0x4010,0x4011,0x4012];
    let info=TmccInfo::assign(&[(Combination::Tc8psk2_3,48)],&ids.map(|id|(id,16))).unwrap();
    let mut tx=Transmitter::new(info).unwrap();
    let mut inputs=ids.map(|id|{
        let data=fs::read(format!("media-{id:04x}.ts")).unwrap();
        let (pkts,tail)=data.as_chunks::<188>();
        assert!(tail.is_empty() && !pkts.is_empty() && pkts.iter().all(|p|p[0]==0x47));
        pkts.to_vec()
    });
    let count=inputs.iter().map(|a|a.len()).max().unwrap().div_ceil(128);
    for (id,packets) in ids.iter().zip(&mut inputs){
        packets.resize(count*128,NULL_PACKET);
        fs::write(format!("expected-{id:04x}.ts"),packets.as_flattened()).unwrap();
    }
    let mut z=tx.null_superframe().symbols;
    for sf in 0..count{
        let streams=inputs.each_ref().map(|p|&p[128*sf..128*(sf+1)]);
        z.extend(tx.superframe(&streams).unwrap().symbols);
    }
    z.extend(&tx.null_superframe().symbols[..FRAME_SYMBOLS]);
    let sys=frontend::system();
    let mut sh=Shaper::new(40e6,sys.symbol_rate_hz,sys.roll_off).unwrap();
    let mut x=vec![];
    sh.push(&z.iter().map(|s|Complex32::new(s.re as f32,s.im as f32)).collect::<Vec<_>>(),&mut x);
    sh.finish(&mut x);
    for (i,v) in x.iter_mut().enumerate(){
        *v*=Complex32::from_polar(0.3,(std::f64::consts::TAU*5800.0*i as f64/40e6+0.7) as f32);
    }
    let mut iq=BufWriter::new(fs::File::create("input.sigmf-data").unwrap());
    for p in frontend::to_input(&x){
        for c in p{iq.write_all(&c.to_le_bytes()).unwrap();}
    }
    iq.flush().unwrap();
    println!("samples={} data_superframes={} packets_per_id={}",x.len(),count,count*128);
}
